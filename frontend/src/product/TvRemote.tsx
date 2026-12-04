import { useEffect, useRef, useState } from "react";
import { Link, useLocation, useNavigate, useParams } from "react-router-dom";
import {
  ArrowLeft,
  Pause,
  Play,
  RotateCcw,
  RotateCw,
  SkipForward,
  Smartphone,
  Square,
  Tv,
} from "lucide-react";
import { api, patch, post, type Effective, type Item } from "./api";
import { Dialog, ErrorNote, Field, Loading, Section, episodeCode } from "./ui";

/** Playing on a TV, every way Sparrow can reach one, in one list:
 *  - a TV paired by code: its own browser shows Sparrow's TV page (anywhere);
 *  - TVs a Sparrow computer sees on its network (at home);
 *  - AirPlay, and the browser's own cast, from the player.
 *  For the first two the phone becomes the remote (the Remote page). */

type Playing = {
  title: string;
  episode: string;
  asset_id: string;
  item_id: string;
} | null;
export type PairedTv = {
  id: string;
  name: string;
  online: boolean;
  here: boolean;
  used: number;
  video: string[];
  playing: Playing;
};
export type NearbyTv = {
  id: string;
  name: string;
  kind: string;
  computer: string;
  playing: Playing;
};
export type Addresses = {
  home: string | null;
  link: string | null;
  local: string;
};
export type TvList = {
  paired: PairedTv[];
  nearby: NearbyTv[];
  addresses: Addresses;
};
type Target =
  | { kind: "screen"; id: string; name: string; video: string[] }
  | { kind: "nearby"; id: string; name: string };
type RemoteStatus = {
  id: string;
  name: string;
  online: boolean;
  computer?: string;
  state: {
    state: string;
    position?: number;
    duration?: number;
    subtitle?: number;
    updated?: number;
    error?: string;
    elsewhere?: string;
  };
  current: {
    session_id: string;
    asset_id: string;
    item_id: string;
    title: string;
    episode: string;
    subtitles: { index: number; label: string; language: string }[];
  } | null;
};

const LAST = "sparrow-last-tv";
const path = (kind: string, id: string) =>
  kind === "screen" ? `/screens/${id}` : `/tvs/nearby/${id}`;
/** iPhone and iPad browsers (Safari, Chrome, all WebKit) can AirPlay; some
 *  don't say so to the page, so offer it on Apple devices regardless. */
export const APPLE_DEVICE =
  typeof navigator !== "undefined" &&
  (/iPad|iPhone|iPod/.test(navigator.userAgent) ||
    (navigator.platform === "MacIntel" && navigator.maxTouchPoints > 1));
const CAN_CAST =
  typeof HTMLMediaElement !== "undefined" &&
  "remote" in HTMLMediaElement.prototype;

export const stamp = (seconds: number) => {
  const total = Math.max(0, Math.floor(seconds || 0));
  const h = Math.floor(total / 3600),
    m = Math.floor((total % 3600) / 60),
    s = String(total % 60).padStart(2, "0");
  return h ? `${h}:${String(m).padStart(2, "0")}:${s}` : `${m}:${s}`;
};

/** A subtitle's name: its own title, else its language in words. */
function trackName(track: { label: string; language: string }) {
  if (track.label && track.label !== track.language) return track.label;
  try {
    const code = track.language.replace(/_/g, "-");
    if (code && code !== "und")
      return new Intl.DisplayNames([navigator.language], { type: "language" }).of(code) || code;
  } catch {
    /* An unknown code: show it as it is. */
  }
  return track.label || "Subtitles";
}

function remember(target: Target) {
  try {
    localStorage.setItem(LAST, JSON.stringify({ kind: target.kind, id: target.id }));
  } catch {
    /* Private browsing: nothing to remember with. */
  }
}
function lastUsed(): { kind: string; id: string } | null {
  try {
    return JSON.parse(localStorage.getItem(LAST) || "null");
  } catch {
    return null;
  }
}

function preferredSubtitle(
  subtitles: { index: number; language: string }[],
  preferences: Effective,
) {
  const prefs = preferences.values;
  if (prefs.subtitle_mode === "off") return -1;
  const preferred = subtitles.find(
    (t) =>
      prefs.subtitle_languages.includes(t.language) ||
      prefs.subtitle_languages.some((l) => t.language.startsWith(l)),
  );
  return (
    preferred?.index ??
    (prefs.subtitle_mode === "always" ? (subtitles[0]?.index ?? -1) : -1)
  );
}

/** Start a playback session the TV can play, from the saved place unless
 *  told otherwise, and send it there. */
export async function startOnTv(
  target: Target,
  assetId: string,
  options: { position?: number; subtitle?: number; audio?: number } = {},
) {
  const { preferences } = await api<{ preferences: Effective }>(
    `/assets/${assetId}`,
  );
  const session = await post<{
    id: string;
    subtitles: { index: number; language: string }[];
  }>("/playback", {
    asset_id: assetId,
    ...(options.position !== undefined ? { position: options.position } : {}),
    ...(options.audio !== undefined ? { audio_index: options.audio } : {}),
    // A paired TV says what its browser plays; other TVs get the safest copy.
    supported_video: target.kind === "screen" ? target.video : ["h264"],
  });
  await post(`${path(target.kind, target.id)}/play`, {
    session_id: session.id,
    subtitle: options.subtitle ?? preferredSubtitle(session.subtitles, preferences),
  });
  remember(target);
}

function shortAddress(addresses: Addresses) {
  return addresses.link || addresses.home || addresses.local;
}

/** How to open Sparrow on a TV: the shortest address, and what happens next. */
function OpenOnTv({ addresses, name }: { addresses: Addresses; name?: string }) {
  const next = addresses.link?.split("/")[0];
  return (
    <ol className="tv-steps">
      <li>
        On {name || "the TV"}, open its web browser.
      </li>
      <li>
        Go to <strong className="tv-address">{shortAddress(addresses)}</strong>
        {next && (
          <span className="muted">
            {" "}
            (next time, just <strong>{next}</strong>)
          </span>
        )}
      </li>
      {!name && <li>Enter the code the TV shows below.</li>}
    </ol>
  );
}

/** Pair a TV by the code its Sparrow page shows. */
export function ConnectTv({
  addresses,
  code: initialCode = "",
  onConnected,
}: {
  addresses: Addresses | null;
  code?: string;
  onConnected: (tv: { id: string; name: string }) => void;
}) {
  const [code, setCode] = useState(initialCode);
  const [name, setName] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  async function connect(event: React.FormEvent) {
    event.preventDefault();
    setBusy(true);
    setError("");
    try {
      onConnected(
        await post<{ id: string; name: string }>("/screens/pair", {
          code,
          name: name.trim() || "TV",
        }),
      );
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusy(false);
    }
  }
  return (
    <form className="tv-connect" onSubmit={connect}>
      {addresses && !initialCode && <OpenOnTv addresses={addresses} />}
      <Field label="Code on the TV">
        <input
          value={code}
          onChange={(e) => setCode(e.target.value.toUpperCase())}
          autoCapitalize="characters"
          autoComplete="off"
          spellCheck={false}
          maxLength={9}
          placeholder="K7Q 2PX"
          className="tv-code-input"
          required
        />
      </Field>
      <Field label="Name this TV" hint="So you can pick it next time.">
        <input
          value={name}
          onChange={(e) => setName(e.target.value)}
          maxLength={40}
          placeholder="Mum’s TV"
        />
      </Field>
      <ErrorNote error={error} />
      <button className="btn primary" disabled={busy || !code.trim()}>
        {busy ? "Connecting…" : "Connect TV"}
      </button>
    </form>
  );
}

function status(tv: PairedTv) {
  if (tv.playing) return `Playing ${tv.playing.title}`;
  if (tv.online) return tv.here ? "Ready, in this house" : "Ready";
  return "Open Sparrow on the TV to use it";
}

/** The Play on TV button and its list of every way to reach a TV. */
export function PlayOnTv({
  assetId,
  position,
  subtitle,
  audio,
  airplay,
  browserCast,
  active = false,
  onActive,
  onLeave,
  startOpen = false,
  className = "tv-button",
}: {
  assetId: string;
  /** Where the phone is now, to carry on from there. */
  position?: () => number | undefined;
  subtitle?: number;
  audio?: number;
  /** From the player: AirPlay's picker, and the browser's own cast. */
  airplay?: () => void;
  browserCast?: () => void;
  /** Already on a TV through AirPlay or the browser's cast. */
  active?: boolean;
  onActive?: () => void;
  onLeave?: () => void;
  startOpen?: boolean;
  className?: string;
}) {
  const [open, setOpen] = useState(startOpen);
  return (
    <>
      <button
        className={`${className}${active ? " on-tv" : ""}`}
        aria-label={active ? "On your TV. Choose where to play" : undefined}
        onClick={() => (active && onActive ? onActive() : setOpen(true))}
      >
        <Tv size={20} strokeWidth={2.25} aria-hidden="true" />
        {active ? "On your TV" : "Play on TV"}
      </button>
      {open && (
        <TvPicker
          assetId={assetId}
          position={position}
          subtitle={subtitle}
          audio={audio}
          airplay={airplay}
          browserCast={browserCast}
          onLeave={onLeave}
          onClose={() => setOpen(false)}
        />
      )}
    </>
  );
}

function TvPicker({
  assetId,
  position,
  subtitle,
  audio,
  airplay,
  browserCast,
  onLeave,
  onClose,
}: {
  assetId: string;
  position?: () => number | undefined;
  subtitle?: number;
  audio?: number;
  airplay?: () => void;
  browserCast?: () => void;
  onLeave?: () => void;
  onClose: () => void;
}) {
  const navigate = useNavigate();
  const fromPlayer = !airplay && !browserCast && (APPLE_DEVICE || CAN_CAST);
  const [list, setList] = useState<TvList | null>(null);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState("");
  const [looking, setLooking] = useState(false);
  const [connecting, setConnecting] = useState(false);
  useEffect(() => {
    let live = true;
    api<TvList>("/tvs")
      .then((found) => {
        if (!live) return;
        setList(found);
        // Nothing to pick: go straight to the simplest next step.
        if (!found.paired.length && !found.nearby.length && !airplay && !browserCast && !fromPlayer)
          setConnecting(true);
      })
      .catch((e) => live && setError((e as Error).message));
    // Ask the Sparrow computers to look again; the list fills in as they answer.
    setLooking(true);
    post<{ nearby: NearbyTv[] }>("/tvs/look")
      .then((found) => live && setList((l) => (l ? { ...l, nearby: found.nearby } : l)))
      .catch(() => {})
      .finally(() => live && setLooking(false));
    return () => {
      live = false;
    };
  }, []);
  async function choose(target: Target) {
    setBusy(target.id);
    setError("");
    try {
      await startOnTv(target, assetId, {
        position: position?.(),
        subtitle,
        audio,
      });
      onLeave?.();
      navigate(`/remote/${target.kind}/${target.id}`);
    } catch (e) {
      setError((e as Error).message);
      setBusy("");
    }
  }
  const last = lastUsed();
  const paired = list?.paired || [];
  const nearby = list?.nearby || [];
  // The obvious choice: a ready TV in this house, else the one used last.
  const suggestion: Target | null = (() => {
    const here = paired.find((t) => t.online && t.here);
    const usedScreen = paired.find((t) => t.id === last?.id && t.online);
    const usedNearby = nearby.find((t) => t.id === last?.id);
    const pick = here || usedScreen;
    if (pick) return { kind: "screen", id: pick.id, name: pick.name, video: pick.video };
    if (usedNearby) return { kind: "nearby", id: usedNearby.id, name: usedNearby.name };
    return null;
  })();
  return (
    <Dialog title="Play on TV" onClose={onClose}>
      <div className="tv-picker">
        <ErrorNote error={error} />
        {!list && !error && <Loading label="Finding TVs" />}
        {list && suggestion && !connecting && (
          <button
            className="btn primary big tv-suggestion"
            disabled={!!busy}
            onClick={() => void choose(suggestion)}
          >
            <Tv size={20} strokeWidth={2.25} aria-hidden="true" />
            {busy === suggestion.id ? "Starting…" : `Play on ${suggestion.name}`}
          </button>
        )}
        {list && !connecting && (
          <ul className="rows tv-options">
            {paired.map((tv) => (
              <li key={tv.id}>
                <button
                  className="tv-option"
                  disabled={!!busy}
                  onClick={() =>
                    void choose({ kind: "screen", id: tv.id, name: tv.name, video: tv.video })
                  }
                >
                  <strong>{tv.name}</strong>
                  <span className={tv.online ? "ready" : "muted"}>
                    {busy === tv.id ? "Starting…" : status(tv)}
                  </span>
                </button>
              </li>
            ))}
            {nearby.map((tv) => (
              <li key={tv.id}>
                <button
                  className="tv-option"
                  disabled={!!busy}
                  onClick={() => void choose({ kind: "nearby", id: tv.id, name: tv.name })}
                >
                  <strong>{tv.name}</strong>
                  <span className="muted">
                    {busy === tv.id
                      ? "Starting…"
                      : tv.playing
                        ? `Playing ${tv.playing.title}`
                        : `${tv.kind} · seen by ${tv.computer}`}
                  </span>
                </button>
              </li>
            ))}
            {airplay && (
              <li>
                <button
                  className="tv-option"
                  onClick={() => {
                    onClose();
                    airplay();
                  }}
                >
                  <strong>AirPlay</strong>
                  <span className="muted">Apple TV and AirPlay TVs near this phone</span>
                </button>
              </li>
            )}
            {browserCast && (
              <li>
                <button
                  className="tv-option"
                  onClick={() => {
                    onClose();
                    browserCast();
                  }}
                >
                  <strong>Cast from this browser</strong>
                  <span className="muted">Chromecast and TVs your browser can reach</span>
                </button>
              </li>
            )}
            {fromPlayer && (
              <li>
                <button
                  className="tv-option"
                  onClick={() =>
                    navigate(`/watch/${assetId}`, { state: { pickTv: true } })
                  }
                >
                  <strong>{APPLE_DEVICE ? "AirPlay" : "Cast from this browser"}</strong>
                  <span className="muted">Opens the player first</span>
                </button>
              </li>
            )}
            <li>
              <button className="tv-option" onClick={() => setConnecting(true)}>
                <strong>Connect a TV</strong>
                <span className="muted">
                  Any TV with a web browser, wherever you are
                </span>
              </button>
            </li>
          </ul>
        )}
        {looking && list && !connecting && (
          <p className="muted tv-looking">Looking for TVs near your Sparrow computers…</p>
        )}
        {list && connecting && (
          <>
            <ConnectTv
              addresses={list.addresses}
              onConnected={(tv) => {
                setConnecting(false);
                void choose({ kind: "screen", id: tv.id, name: tv.name, video: ["h264"] });
              }}
            />
            {(paired.length > 0 || nearby.length > 0 || airplay || browserCast || fromPlayer) && (
              <button className="btn quiet" onClick={() => setConnecting(false)}>
                Back to the list
              </button>
            )}
          </>
        )}
      </div>
    </Dialog>
  );
}

const SAYS: Record<string, string> = {
  loading: "Starting…",
  playing: "Playing",
  paused: "Paused",
  needs_ok: "Press OK on the TV remote for sound",
  stopped: "Stopped",
  idle: "Stopped",
  ended: "Finished",
  finished: "Finished",
  elsewhere: "The TV is showing something else now",
};

/** The phone as the remote for a TV playing from Sparrow. */
export function Remote() {
  const { kind = "screen", id = "" } = useParams();
  const navigate = useNavigate();
  const base = path(kind, id);
  const [remote, setRemote] = useState<RemoteStatus | null>(null);
  const [error, setError] = useState("");
  const [addresses, setAddresses] = useState<Addresses | null>(null);
  const [seeking, setSeeking] = useState<number | null>(null);
  const [busy, setBusy] = useState(false);
  const polled = useRef(0);
  const [, tick] = useState(0);
  const refresh = async () => {
    try {
      const next = await api<RemoteStatus>(base);
      polled.current = Date.now();
      setRemote(next);
      setError("");
      return next;
    } catch (e) {
      setError((e as Error).message);
      return null;
    }
  };
  useEffect(() => {
    void refresh();
    const timer = window.setInterval(() => void refresh(), 1500);
    const clock = window.setInterval(() => tick((n) => n + 1), 500);
    api<TvList>("/tvs")
      .then((l) => setAddresses(l.addresses))
      .catch(() => {});
    return () => {
      clearInterval(timer);
      clearInterval(clock);
    };
  }, [base]);
  const current = remote?.current;
  const state = remote?.state.state || "loading";
  const duration = remote?.state.duration || 0;
  // Between checks the picture moves on; so does the bar.
  const moving = state === "playing" || state === "needs_ok";
  const position = Math.min(
    duration || Infinity,
    (remote?.state.position || 0) +
      (moving && polled.current ? (Date.now() - polled.current) / 1000 : 0),
  );
  const siblings = useNextEpisode(current?.item_id, current?.asset_id);
  async function control(action: string, extra: Record<string, unknown> = {}) {
    setBusy(true);
    try {
      setRemote(await post<RemoteStatus>(`${base}/control`, { action, ...extra }));
      polled.current = Date.now();
      setError("");
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusy(false);
    }
  }
  async function handBack() {
    if (!current) return;
    const asset = current.asset_id;
    const before = remote?.state.updated ?? 0;
    await control("stop");
    // Wait for the TV's own report after stopping (it saves where it got
    // to), so the phone resumes there; give up after three seconds.
    for (let i = 0; i < 6; i++) {
      const next = await refresh();
      if (
        !next ||
        next.state.state === "offline" ||
        ((next.state.updated ?? 0) > before &&
          ["stopped", "idle", "ended", "finished"].includes(next.state.state))
      )
        break;
      await new Promise((r) => setTimeout(r, 500));
    }
    navigate(`/watch/${asset}`, { replace: true });
  }
  async function playNext() {
    if (!siblings || !remote) return;
    setBusy(true);
    try {
      const target: Target =
        kind === "screen"
          ? { kind: "screen", id, name: remote.name, video: (remote as unknown as PairedTv).video || ["h264"] }
          : { kind: "nearby", id, name: remote.name };
      await startOnTv(target, siblings.id, { position: 0 });
      await refresh();
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusy(false);
    }
  }
  const name = remote?.name || "the TV";
  const away = state === "waiting" || state === "offline";
  const finished = state === "ended" || state === "finished";
  return (
    <main id="main-content" className="remote">
      <header className="remote-top">
        <button
          className="control"
          aria-label="Back"
          onClick={() =>
            (window.history.state?.idx ?? 0) > 0
              ? navigate(-1)
              : navigate(current ? `/items/${current.item_id}` : "/")
          }
        >
          <ArrowLeft size={22} strokeWidth={2.5} />
        </button>
        <p className="remote-where">
          <Tv size={18} strokeWidth={2.25} aria-hidden="true" /> On {name}
        </p>
      </header>
      {!remote && !error && <Loading page label="Reaching the TV" />}
      <ErrorNote error={error} retry={() => void refresh()} />
      {remote && (
        <>
          <h1 className="remote-title">
            {current?.title || "Nothing playing"}
            {current?.episode && <span className="num"> {current.episode}</span>}
          </h1>
          <p className={`remote-state ${state}`} role="status">
            {away
              ? state === "waiting"
                ? `Waiting for ${name}. Open Sparrow on the TV and it starts.`
                : `${name} isn’t open. Open Sparrow on the TV to play there.`
              : state === "failed"
                ? remote.state.error || "The TV couldn’t play this."
                : remote.state.elsewhere
                  ? `The TV is showing ${remote.state.elsewhere}.`
                  : SAYS[state] || "Stopped"}
          </p>
          {away && addresses && <OpenOnTv addresses={addresses} name={name} />}
          {current && duration > 0 && (
            <div className="remote-seek">
              <input
                type="range"
                min={0}
                max={duration}
                step={1}
                value={seeking ?? position}
                aria-label="Position"
                aria-valuetext={stamp(seeking ?? position)}
                onChange={(e) => setSeeking(Number(e.target.value))}
                onPointerUp={() => {
                  if (seeking !== null) void control("seek", { position: seeking });
                  setSeeking(null);
                }}
                onKeyUp={() => {
                  if (seeking !== null) void control("seek", { position: seeking });
                  setSeeking(null);
                }}
              />
              <div className="remote-times num">
                <span>{stamp(seeking ?? position)}</span>
                <span>-{stamp(Math.max(0, duration - (seeking ?? position)))}</span>
              </div>
            </div>
          )}
          {current && !finished && (
            <div className="remote-controls">
              <button
                className="control"
                aria-label="Back 10 seconds"
                disabled={busy}
                onClick={() => void control("seek", { position: Math.max(0, position - 10) })}
              >
                <RotateCcw size={26} strokeWidth={2.25} />
              </button>
              <button
                className="control remote-play"
                aria-label={moving ? "Pause" : "Play"}
                disabled={busy || away}
                onClick={() => void control(moving ? "pause" : "resume")}
              >
                {moving ? (
                  <Pause size={34} fill="currentColor" strokeWidth={0} />
                ) : (
                  <Play size={34} fill="currentColor" strokeWidth={0} />
                )}
              </button>
              <button
                className="control"
                aria-label="Forward 30 seconds"
                disabled={busy}
                onClick={() => void control("seek", { position: position + 30 })}
              >
                <RotateCw size={26} strokeWidth={2.25} />
              </button>
            </div>
          )}
          {current && current.subtitles.length > 0 && !finished && (
            <Field label="Subtitles">
              <select
                value={remote.state.subtitle ?? -1}
                onChange={(e) => void control("subtitle", { index: Number(e.target.value) })}
              >
                <option value={-1}>Off</option>
                {current.subtitles.map((t) => (
                  <option key={t.index} value={t.index}>
                    {trackName(t)}
                  </option>
                ))}
              </select>
            </Field>
          )}
          {finished && siblings && (
            <button className="btn primary big" disabled={busy} onClick={() => void playNext()}>
              <SkipForward size={20} strokeWidth={2.25} aria-hidden="true" />
              Play {episodeCode(siblings)} on {name}
            </button>
          )}
          {current && (
            <div className="remote-actions">
              <button className="btn" disabled={busy} onClick={() => void handBack()}>
                <Smartphone size={18} strokeWidth={2.25} aria-hidden="true" />
                Watch on this phone
              </button>
              {!finished && (
                <button className="btn quiet" disabled={busy} onClick={() => void control("stop")}>
                  <Square size={16} strokeWidth={2.5} aria-hidden="true" />
                  Stop
                </button>
              )}
            </div>
          )}
        </>
      )}
    </main>
  );
}

function useNextEpisode(itemId?: string, assetId?: string) {
  const [next, setNext] = useState<Item["assets"][number] | null>(null);
  useEffect(() => {
    setNext(null);
    if (!itemId || !assetId) return;
    let live = true;
    api<Item>(`/items/${itemId}`)
      .then((item) => {
        const order = (a: { season?: number | null; episode?: number | null }) =>
          (a.season ?? 1) * 10000 + (a.episode || 0);
        const now = item.assets.find((a) => a.id === assetId);
        if (!live || !now?.episode) return;
        setNext(
          item.assets
            .filter((a) => a.state === "ready" && a.episode && order(a) > order(now))
            .sort((a, b) => order(a) - order(b))[0] || null,
        );
      })
      .catch(() => {});
    return () => {
      live = false;
    };
  }, [itemId, assetId]);
  return next;
}

/** Opened from the QR code on a TV: connect it to this person. */
export function TvLink() {
  const location = useLocation();
  const code = new URLSearchParams(location.hash.slice(1)).get("code") || "";
  const [done, setDone] = useState<{ name: string } | null>(null);
  return (
    <main id="main-content" className="page narrow tv-link">
      <h1>Connect a TV</h1>
      {done ? (
        <>
          <p>
            <strong>{done.name}</strong> is connected. Choose something to watch,
            then tap <strong>Play on TV</strong>.
          </p>
          <Link className="btn primary" to="/">
            Choose something
          </Link>
        </>
      ) : (
        <ConnectTv addresses={null} code={code} onConnected={setDone} />
      )}
    </main>
  );
}

/** Settings: the TVs this person has connected. */
export function TvSettings() {
  const [list, setList] = useState<TvList | null>(null);
  const [error, setError] = useState("");
  const [adding, setAdding] = useState(false);
  const [renaming, setRenaming] = useState<{ id: string; name: string } | null>(null);
  const load = () =>
    api<TvList>("/tvs")
      .then(setList)
      .catch((e) => setError((e as Error).message));
  useEffect(() => {
    void load();
  }, []);
  async function act(work: () => Promise<unknown>) {
    setError("");
    try {
      await work();
      await load();
    } catch (e) {
      setError((e as Error).message);
    }
  }
  return (
    <Section
      title="TVs"
      description="TVs you’ve connected with a code. Open Sparrow in the TV’s browser, then use Play on TV on your phone. A TV you don’t use for 90 days is forgotten."
      action={
        <button className="btn" onClick={() => setAdding(true)}>
          Connect a TV
        </button>
      }
    >
      <ErrorNote error={error} />
      {list && !list.paired.length && <p className="muted">No TVs connected yet.</p>}
      {list && list.paired.length > 0 && (
        <ul className="rows">
          {list.paired.map((tv) => (
            <li className="row" key={tv.id}>
              <div>
                {renaming?.id === tv.id ? (
                  <form
                    className="tv-rename"
                    onSubmit={(e) => {
                      e.preventDefault();
                      void act(() => patch(`/screens/${tv.id}`, { name: renaming.name })).then(
                        () => setRenaming(null),
                      );
                    }}
                  >
                    <Field label="Name">
                      <input
                        value={renaming.name}
                        maxLength={40}
                        autoFocus
                        onChange={(e) => setRenaming({ id: tv.id, name: e.target.value })}
                      />
                    </Field>
                    <button className="btn">Save</button>
                  </form>
                ) : (
                  <>
                    <h3>{tv.name}</h3>
                    <p>
                      {tv.online ? "Ready" : "Not open now"} · last used{" "}
                      {new Date(tv.used * 1000).toLocaleDateString()}
                    </p>
                  </>
                )}
              </div>
              {renaming?.id !== tv.id && (
                <span className="row-actions">
                  <button className="btn quiet" onClick={() => setRenaming({ id: tv.id, name: tv.name })}>
                    Rename
                  </button>
                  <button
                    className="btn danger"
                    onClick={() => void act(() => api(`/screens/${tv.id}`, { method: "DELETE" }))}
                  >
                    Forget
                  </button>
                </span>
              )}
            </li>
          ))}
        </ul>
      )}
      {adding && list && (
        <Dialog title="Connect a TV" onClose={() => setAdding(false)}>
          <ConnectTv
            addresses={list.addresses}
            onConnected={() => {
              setAdding(false);
              void load();
            }}
          />
        </Dialog>
      )}
    </Section>
  );
}

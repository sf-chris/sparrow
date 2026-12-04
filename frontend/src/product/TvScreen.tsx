import { useEffect, useRef, useState } from "react";
import { Logotype } from "./Brand";
import { QrCode } from "./PhoneSignIn";

/** Sparrow's TV page: opened in a TV's own web browser, it shows a code to
 *  connect it to a phone, then plays whatever that phone chooses and tells
 *  Sparrow where it is. No sign-in: the TV keeps its own key (see screens.py).
 *  Made for ten feet away and a remote with arrows and OK. */

const KEY = "sparrow-screen";
const AFTER = "sparrow-screen-after";
type Welcome = {
  id: string;
  code: string;
  code_expires: number;
  people: string[];
  token?: string;
};
type Subtitle = { index: number; label: string; language: string; url: string };
type PlayCommand = {
  type: "play";
  seq: number;
  session_id: string;
  mode: "direct" | "copy" | "hls";
  url: string;
  subtitles: Subtitle[];
  subtitle: number;
  position: number;
  duration: number;
  title: string;
  episode: string;
};
type Command =
  | PlayCommand
  | { type: "pause" | "resume" | "stop" | "people"; seq: number }
  | { type: "seek"; seq: number; position: number }
  | { type: "subtitle"; seq: number; index: number };

const NATIVE_HLS =
  typeof document !== "undefined" &&
  !!document.createElement("video").canPlayType("application/vnd.apple.mpegurl");

/** What this TV's browser plays well, so Sparrow sends the file as it is
 *  when it can, and a converted copy when it can't. */
function abilities() {
  const element = document.createElement("video");
  const sure = (type: string) => element.canPlayType(type) === "probably";
  const video = ["h264"];
  if (sure('video/mp4; codecs="hvc1.1.6.L120.90"')) video.push("hevc");
  if (sure('video/webm; codecs="vp9"')) video.push("vp9");
  if (sure('video/mp4; codecs="av01.0.08M.08"')) video.push("av1");
  return { video, hls: NATIVE_HLS, mse: "MediaSource" in window };
}

async function call<T>(path: string, token: string | null, init: RequestInit = {}): Promise<T> {
  const response = await fetch(`/api/v1${path}`, {
    ...init,
    headers: {
      "Content-Type": "application/json",
      ...(token ? { Authorization: `Screen ${token}` } : {}),
    },
  });
  if (!response.ok) {
    const body = await response.json().catch(() => ({}));
    throw Object.assign(new Error(body.detail || "Sparrow didn’t answer."), {
      status: response.status,
    });
  }
  return response.json();
}

const stamp = (seconds: number) => {
  const total = Math.max(0, Math.floor(seconds || 0));
  const h = Math.floor(total / 3600),
    m = Math.floor((total % 3600) / 60),
    s = String(total % 60).padStart(2, "0");
  return h ? `${h}:${String(m).padStart(2, "0")}:${s}` : `${m}:${s}`;
};
const spaced = (code: string) => `${code.slice(0, 3)} ${code.slice(3)}`;

export default function TvScreen() {
  const video = useRef<HTMLVideoElement>(null);
  const token = useRef<string | null>(null);
  const current = useRef<PlayCommand | null>(null);
  const needsOk = useRef(false);
  const chosen = useRef(-1);
  const destroy = useRef<() => void>(() => {});
  const [welcome, setWelcome] = useState<Welcome | null>(null);
  const [now, setNow] = useState<PlayCommand | null>(null);
  const [subtitle, setSubtitle] = useState(-1);
  const [problem, setProblem] = useState("");
  const [reconnecting, setReconnecting] = useState(false);
  const [askOk, setAskOk] = useState(false);
  const [overlay, setOverlay] = useState(true);
  const [time, setTime] = useState(0);
  const [paused, setPaused] = useState(true);
  const hide = useRef(0);
  const okButton = useRef<HTMLButtonElement>(null);

  useEffect(() => {
    document.title = "Sparrow on TV";
  }, []);

  function show() {
    setOverlay(true);
    clearTimeout(hide.current);
    hide.current = window.setTimeout(() => setOverlay(false), 4000);
  }

  function report(state?: string, error = "") {
    const element = video.current,
      playing = current.current;
    if (!element || !token.current) return;
    const s =
      state ??
      (element.ended
        ? "ended"
        : element.paused
          ? "paused"
          : needsOk.current
            ? "needs_ok"
            : "playing");
    void call("/screen/state", token.current, {
      method: "POST",
      keepalive: true,
      body: JSON.stringify({
        state: s,
        position: element.currentTime || 0,
        duration: Number.isFinite(element.duration) ? element.duration : playing?.duration || 0,
        subtitle: chosen.current,
        session_id: playing?.session_id || "",
        error: error.slice(0, 200),
      }),
    }).catch(() => {});
  }

  function showSubtitle(index: number) {
    chosen.current = index;
    setSubtitle(index);
    const element = video.current;
    if (!element) return;
    element.querySelectorAll("track").forEach((track) => {
      track.track.mode = track.dataset.index === String(index) ? "showing" : "disabled";
    });
  }

  async function start() {
    const element = video.current;
    if (!element) return;
    try {
      await element.play();
    } catch (error) {
      if ((error as Error).name !== "NotAllowedError") return;
      // A browser won't start sound without a press on the remote; start
      // the picture now and ask for one press of OK.
      needsOk.current = true;
      setAskOk(true);
      element.muted = true;
      await element.play().catch(() => {});
      report("needs_ok");
      setTimeout(() => okButton.current?.focus(), 50);
    }
  }

  function unmute() {
    const element = video.current;
    if (!element) return;
    element.muted = false;
    needsOk.current = false;
    setAskOk(false);
    if (element.paused) void element.play().catch(() => {});
    report();
  }

  function stop() {
    report("stopped");
    destroy.current();
    destroy.current = () => {};
    const element = video.current;
    if (element) {
      element.pause();
      element.removeAttribute("src");
      element.load();
    }
    current.current = null;
    needsOk.current = false;
    setAskOk(false);
    setNow(null);
  }

  async function play(command: PlayCommand) {
    if (current.current) stop();
    const element = video.current;
    if (!element) return;
    current.current = command;
    setProblem("");
    setNow(command);
    show();
    setTime(command.position);
    element.muted = false;
    chosen.current = command.subtitle;
    setSubtitle(command.subtitle);
    const failed = (message: string) => {
      setProblem(message);
      report("failed", message);
    };
    if (command.mode === "direct" || NATIVE_HLS) {
      const ready = () => {
        element.currentTime = command.position;
        showSubtitle(chosen.current);
        void start();
      };
      element.addEventListener("loadedmetadata", ready, { once: true });
      element.src = command.url;
      destroy.current = () => element.removeEventListener("loadedmetadata", ready);
      return;
    }
    try {
      const { default: Hls } = await import("hls.js");
      if (current.current !== command) return;
      if (!Hls.isSupported()) {
        failed("This TV’s browser can’t play this video. Try AirPlay or a Sparrow computer near the TV.");
        return;
      }
      const hls = new Hls({
        startPosition: command.position,
        maxBufferLength: 30,
        maxMaxBufferLength: 60,
        fragLoadingMaxRetry: 4,
      });
      destroy.current = () => hls.destroy();
      hls.on(Hls.Events.MANIFEST_PARSED, () => {
        showSubtitle(chosen.current);
        void start();
      });
      hls.on(Hls.Events.ERROR, (_, data) => {
        if (data.fatal) failed("Playback stopped. Check that the home server and its storage are on.");
      });
      hls.loadSource(command.url);
      hls.attachMedia(element);
    } catch {
      failed("The player didn’t load. Refresh this page.");
    }
  }

  function handle(command: Command) {
    const element = video.current;
    switch (command.type) {
      case "play":
        void play(command);
        break;
      case "pause":
        element?.pause();
        break;
      case "resume":
        void start();
        break;
      case "seek":
        if (element) element.currentTime = command.position;
        show();
        break;
      case "subtitle":
        showSubtitle(command.index);
        report();
        break;
      case "stop":
        stop();
        break;
    }
  }

  // Keep a line open to Sparrow: commands arrive as soon as the phone sends them.
  useEffect(() => {
    let live = true;
    let after = Number(sessionStorage.getItem(AFTER) || 0);
    (async () => {
      let delay = 1000;
      while (live) {
        try {
          if (!token.current) {
            const opened = await call<Welcome>("/screen/start", null, {
              method: "POST",
              body: JSON.stringify({
                token: localStorage.getItem(KEY) || "",
                abilities: abilities(),
              }),
            });
            if (opened.token) localStorage.setItem(KEY, opened.token);
            token.current = opened.token || localStorage.getItem(KEY);
            setWelcome(opened);
          }
          const answer = await call<Welcome & { commands: Command[]; seq: number }>(
            `/screen/wait?after=${after}`,
            token.current,
          );
          if (!live) return;
          setWelcome(answer);
          setReconnecting(false);
          delay = 1000;
          if (answer.seq < after) after = 0; // Sparrow restarted: count afresh.
          for (const command of answer.commands) {
            if (command.seq <= after) continue;
            after = command.seq;
            handle(command);
          }
          sessionStorage.setItem(AFTER, String(after));
        } catch (error) {
          if (!live) return;
          if ((error as { status?: number }).status === 401) {
            localStorage.removeItem(KEY);
            token.current = null;
            after = 0;
            continue;
          }
          setReconnecting(true);
          await new Promise((r) => setTimeout(r, delay));
          delay = Math.min(15000, delay * 2);
          token.current = null; // Say hello again: Sparrow may have restarted.
        }
      }
    })();
    return () => {
      live = false;
    };
  }, []);

  // Tell Sparrow where the picture is, so the place is saved and the phone sees it.
  useEffect(() => {
    const element = video.current;
    if (!element) return;
    const events: [string, () => void][] = [
      ["playing", () => (setPaused(false), report())],
      ["pause", () => (setPaused(true), report(), show())],
      ["seeked", () => report()],
      ["ended", () => report("ended")],
      ["timeupdate", () => setTime(element.currentTime)],
      [
        "error",
        () => {
          if (!current.current) return;
          const message = "This TV couldn’t play this copy.";
          setProblem(message);
          report("failed", message);
        },
      ],
    ];
    events.forEach(([name, fn]) => element.addEventListener(name, fn));
    const timer = window.setInterval(() => {
      if (current.current && !element.paused) report();
    }, 5000);
    return () => {
      events.forEach(([name, fn]) => element.removeEventListener(name, fn));
      clearInterval(timer);
    };
  }, []);

  // The TV remote: OK plays and pauses (and turns the sound on), arrows skip.
  useEffect(() => {
    const keys = (event: KeyboardEvent) => {
      const element = video.current;
      if (!element || !current.current) return;
      const key = event.key;
      if (["Enter", " ", "MediaPlayPause", "MediaPlay", "MediaPause"].includes(key)) {
        event.preventDefault();
        if (needsOk.current) unmute();
        else if (key === "MediaPause" || (!element.paused && key !== "MediaPlay")) element.pause();
        else void start();
        show();
      } else if (key === "ArrowLeft" || key === "MediaRewind") {
        element.currentTime = Math.max(0, element.currentTime - 10);
        show();
      } else if (key === "ArrowRight" || key === "MediaFastForward") {
        element.currentTime = element.currentTime + 10;
        show();
      } else if (key === "ArrowUp" || key === "ArrowDown") {
        show();
      }
    };
    window.addEventListener("keydown", keys);
    return () => window.removeEventListener("keydown", keys);
  }, []);

  // Keep the screen awake while waiting for the phone.
  useEffect(() => {
    let lock: { release: () => Promise<void> } | null = null;
    const wake = async () => {
      try {
        lock = await (navigator as Navigator & {
          wakeLock?: { request: (type: "screen") => Promise<{ release: () => Promise<void> }> };
        }).wakeLock?.request("screen") ?? null;
      } catch {
        /* Not offered on this TV. */
      }
    };
    void wake();
    const visible = () => document.visibilityState === "visible" && void wake();
    document.addEventListener("visibilitychange", visible);
    return () => {
      document.removeEventListener("visibilitychange", visible);
      void lock?.release().catch(() => {});
    };
  }, []);

  const people = welcome?.people || [];
  const nextTime = window.location.hostname.match(/\.h\.(.+)$/)?.[1];
  const duration = now?.duration || 0;
  return (
    <main className={`tv-screen${now ? " playing" : ""}`}>
      <video
        ref={video}
        className="tv-video"
        playsInline
        crossOrigin="anonymous"
        hidden={!now}
      >
        {now?.subtitles.map((t) => (
          <track
            key={`${now.session_id}-${t.index}`}
            kind="subtitles"
            src={t.url}
            srcLang={t.language || "und"}
            label={t.label}
            data-index={t.index}
            default={t.index === subtitle}
          />
        ))}
      </video>
      {now && (overlay || paused || askOk || problem) && (
        <div className="tv-overlay">
          <h1>
            {now.title}
            {now.episode && <span className="num"> {now.episode}</span>}
          </h1>
          {duration > 0 && (
            <div className="tv-progress" aria-hidden="true">
              <div style={{ width: `${Math.min(100, (time / duration) * 100)}%` }} />
            </div>
          )}
          <p className="num">
            {stamp(time)} / {stamp(duration)}
            {paused && !askOk ? " · Paused" : ""}
          </p>
          {askOk && (
            <button ref={okButton} className="tv-ok" onClick={unmute}>
              Press OK for sound
            </button>
          )}
          {problem && <p className="tv-problem">{problem}</p>}
        </div>
      )}
      {!now && (
        <div className="tv-home">
          <Logotype className="tv-logo" />
          {!welcome ? (
            <p className="tv-lead">Opening Sparrow…</p>
          ) : people.length === 0 ? (
            <section className="tv-pair">
              <div>
                <h1>Watch on this TV</h1>
                <ol>
                  <li>On your phone, open Sparrow and choose something to watch.</li>
                  <li>
                    Tap <strong>Play on TV</strong>, then <strong>Connect a TV</strong>.
                  </li>
                  <li>Enter this code, or scan it:</li>
                </ol>
                <p className="tv-code" aria-label={`Code ${welcome.code.split("").join(" ")}`}>
                  {spaced(welcome.code)}
                </p>
              </div>
              <QrCode
                text={`${window.location.origin}/tv/link#code=${welcome.code}`}
                label="Scan with your phone to connect this TV"
              />
            </section>
          ) : (
            <section className="tv-ready">
              <h1>Ready</h1>
              <p className="tv-lead">
                On your phone, choose something and tap <strong>Play on TV</strong>.
              </p>
              <p className="tv-small">
                Connected to {people.join(", ")}. Another phone? Code{" "}
                <strong className="num">{spaced(welcome.code)}</strong>
              </p>
            </section>
          )}
          {problem && <p className="tv-problem">{problem}</p>}
          {reconnecting && <p className="tv-small">Reconnecting to Sparrow…</p>}
          {nextTime && <p className="tv-small">Next time, just go to {nextTime}</p>}
          <a className="tv-small tv-signin" href="/login?here=1">
            Sign in on this TV instead
          </a>
        </div>
      )}
    </main>
  );
}

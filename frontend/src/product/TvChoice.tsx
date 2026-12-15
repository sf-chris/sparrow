import { useEffect, useRef } from "react";
import { Airplay, Cast, Tv } from "lucide-react";
import { type Screen } from "./googleCast";

/** Play on TV, for someone with TVs of their own (Sparrow's TV app): those
 *  TVs, the browser's other way to a TV (Chromecast or AirPlay) if it has
 *  one, and Connect a TV. Under the button; Not now, Escape, a choice or a
 *  tap anywhere else closes it, and it never covers the controls. */
export default function TvChoice({
  screens,
  current,
  other,
  onScreen,
  onOther,
  onConnect,
  onClose,
}: {
  screens: Screen[];
  /** The Sparrow TV playing now, by name. */
  current: string;
  other: { name: string; airplay: boolean } | null;
  onScreen: (screen: Screen) => void;
  onOther: () => void;
  onConnect: () => void;
  onClose: () => void;
}) {
  const panel = useRef<HTMLDivElement>(null);
  useEffect(() => {
    const key = (event: KeyboardEvent) => {
      if (event.key === "Escape") {
        event.stopPropagation();
        onClose();
      }
    };
    const away = (event: PointerEvent) => {
      const target = event.target as Element | null;
      if (panel.current?.contains(target) || target?.closest(".tv-button")) return;
      // The tap only closes the list: it doesn't also pause the film under it.
      const swallow = (next: Event) => {
        next.stopPropagation();
        next.preventDefault();
      };
      for (const type of ["pointerup", "click"])
        document.addEventListener(type, swallow, { capture: true, once: true });
      window.setTimeout(() => {
        for (const type of ["pointerup", "click"]) document.removeEventListener(type, swallow, true);
      }, 600);
      onClose();
    };
    document.addEventListener("keydown", key, true);
    document.addEventListener("pointerdown", away, true);
    return () => {
      document.removeEventListener("keydown", key, true);
      document.removeEventListener("pointerdown", away, true);
    };
  }, [onClose]);
  return (
    <div className="theatre-offer tv-choice" role="dialog" aria-labelledby="tv-choice-title" ref={panel}>
      <h2 id="tv-choice-title">Play on</h2>
      <ul>
        {screens.map((screen, i) => {
          const on = screen.name === current;
          return (
            <li key={screen.id}>
              <button
                type="button"
                className={on ? "on" : undefined}
                aria-current={on || undefined}
                autoFocus={i === 0}
                onClick={() => (on ? onClose() : onScreen(screen))}
              >
                <Tv size={20} strokeWidth={2} aria-hidden="true" />
                <span>{screen.name}</span>
                <small>{on ? "Playing" : screen.online ? "Ready" : "Off"}</small>
              </button>
            </li>
          );
        })}
        {other && (
          <li>
            <button type="button" onClick={onOther}>
              {other.airplay ? (
                <Airplay size={20} strokeWidth={2} aria-hidden="true" />
              ) : (
                <Cast size={20} strokeWidth={2} aria-hidden="true" />
              )}
              <span>{other.name}</span>
            </button>
          </li>
        )}
      </ul>
      <div className="offer-actions">
        <button type="button" className="btn quiet" onClick={onConnect}>
          Connect a TV
        </button>
        <button type="button" className="btn quiet" onClick={onClose}>
          Not now
        </button>
      </div>
    </div>
  );
}

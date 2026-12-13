import { useCallback, useEffect, useRef, useState, type ReactNode } from "react";
import { createPortal } from "react-dom";
import { RotateCcw } from "lucide-react";

type Offer = { id: number; message: ReactNode; undo: () => void };

/**
 * A change that takes something away, offered back for a few seconds: a bar
 * at the foot of the screen with Undo. Pointing at it or focusing it holds
 * the time; a new offer replaces the last.
 */
export function useUndo(ms = 5000) {
  const [offer, setOffer] = useState<Offer | null>(null);
  const [held, setHeld] = useState(false);
  // Time left on the offer showing, kept while it's held.
  const left = useRef(ms);
  const current = useRef(0);

  useEffect(() => {
    if (!offer || held) return;
    const id = offer.id;
    const started = Date.now();
    const timer = window.setTimeout(() => setOffer(null), left.current);
    return () => {
      clearTimeout(timer);
      if (current.current === id) left.current = Math.max(0, left.current - (Date.now() - started));
    };
  }, [offer, held]);

  const offerUndo = useCallback(
    (message: ReactNode, undo: () => void) => {
      const id = Date.now() + Math.random();
      current.current = id;
      left.current = ms;
      setHeld(false);
      setOffer({ id, message, undo });
    },
    [ms],
  );

  const bar = offer
    ? createPortal(
        <div
          key={offer.id}
          className={`undo-bar${held ? " held" : ""}`}
          role="status"
          onPointerEnter={() => setHeld(true)}
          onPointerLeave={() => setHeld(false)}
          onFocus={() => setHeld(true)}
          onBlur={() => setHeld(false)}
        >
          <span className="undo-text">{offer.message}</span>
          <button
            type="button"
            className="undo-button"
            onClick={() => {
              offer.undo();
              setOffer(null);
            }}
          >
            <RotateCcw size={15} strokeWidth={2.5} aria-hidden="true" />
            Undo
          </button>
          <i className="undo-time" style={{ animationDuration: `${ms}ms` }} aria-hidden="true" />
        </div>,
        document.body,
      )
    : null;
  return [bar, offerUndo] as const;
}

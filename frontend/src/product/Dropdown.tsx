import {
  useCallback,
  useEffect,
  useId,
  useLayoutEffect,
  useRef,
  useState,
  type CSSProperties,
  type KeyboardEvent as ReactKeyboardEvent,
  type ReactNode,
} from "react";
import { createPortal } from "react-dom";
import { Check, ChevronDown } from "lucide-react";

/** A small coloured ball beside a choice (where someone is with a title). */
export type Dot = "blue" | "accent" | "ink" | "grey" | "red";

export type Choice<V extends string = string> = {
  value: V;
  label: string;
  /** Shorter text for the closed control ("Any" for "Any status"). */
  short?: string;
  /** A line under the label in the menu. */
  hint?: string;
  /** How many this choice leaves, shown at the menu's right edge. */
  count?: number;
  dot?: Dot;
  /** A destructive action, set in red. */
  danger?: boolean;
  disabled?: boolean;
};
export type DropdownOption<V extends string = string> =
  | Choice<V>
  | { separator: true }
  | { group: string };

const isChoice = <V extends string>(o: DropdownOption<V>): o is Choice<V> =>
  "value" in o;
const choosable = <V extends string>(o: DropdownOption<V>) =>
  isChoice(o) && !o.disabled;

/** Phones get the menu as a sheet from the bottom. */
const SHEET = "(max-width: 35rem)";

/**
 * One dropdown for every choice in Sparrow: filters, a title's status,
 * settings, the player. `field` is the boxed control with an optional label
 * inside ("Sort A–Z"), `pill` the round one on a title, `bar` for dark bars,
 * `ghost` inside a sentence. Keys: ↓/Enter/Space open; ↑↓ Home End move;
 * letters jump; Enter picks; Esc closes.
 */
export function Dropdown<V extends string>({
  value,
  options,
  onChange,
  label,
  icon,
  title,
  ariaLabel,
  variant = "field",
  placeholder,
  className = "",
  disabled = false,
}: {
  value: V;
  options: DropdownOption<V>[];
  onChange: (value: V) => void;
  /** Shown inside the control before the value. */
  label?: string;
  /** An icon at the control's start, before the label. */
  icon?: ReactNode;
  /** The phone sheet's heading; the label otherwise. */
  title?: string;
  /** The control's name for screen readers, before its value. */
  ariaLabel?: string;
  variant?: "field" | "pill" | "bar" | "ghost";
  /** Shown when the value is none of the choices. */
  placeholder?: string;
  className?: string;
  disabled?: boolean;
}) {
  const id = useId();
  const trigger = useRef<HTMLButtonElement>(null);
  const list = useRef<HTMLDivElement>(null);
  const [open, setOpen] = useState(false);
  const [sheet, setSheet] = useState(false);
  const [active, setActive] = useState(-1);
  const [place, setPlace] = useState<CSSProperties>({ visibility: "hidden" });
  const [up, setUp] = useState(false);
  const typed = useRef({ text: "", at: 0 });

  const current = options.find(
    (o): o is Choice<V> => isChoice(o) && o.value === value,
  );
  const shown = current ? current.short || current.label : placeholder || "";
  const name = ariaLabel || label;

  const close = useCallback((focus: boolean) => {
    setOpen(false);
    if (focus) trigger.current?.focus({ preventScroll: true });
  }, []);

  function show() {
    if (disabled) return;
    const selected = options.findIndex((o) => choosable(o) && isChoice(o) && o.value === value);
    setActive(selected >= 0 ? selected : options.findIndex(choosable));
    setSheet(window.matchMedia(SHEET).matches);
    setPlace({ visibility: "hidden" });
    setOpen(true);
  }

  // Under the control (above when there's no room), kept on screen.
  const position = useCallback(() => {
    const button = trigger.current;
    const menu = list.current;
    if (!button || !menu || sheet) return;
    const r = button.getBoundingClientRect();
    const width = Math.max(r.width, 176);
    menu.style.minWidth = `${width}px`;
    const w = menu.offsetWidth;
    const h = menu.offsetHeight;
    let left = r.left;
    if (left + w > window.innerWidth - 12) left = Math.max(12, r.right - w);
    const below = window.innerHeight - r.bottom - 12;
    const flip = below < h + 8 && r.top > below;
    setUp(flip);
    setPlace({ left, top: flip ? r.top - h - 6 : r.bottom + 6, minWidth: width });
  }, [sheet]);

  useLayoutEffect(() => {
    if (!open) return;
    position();
    // Placed, so shown: a hidden menu can't take focus, and its keys
    // (Escape, arrows) would go to the control instead.
    if (list.current) list.current.style.visibility = "";
    list.current?.focus({ preventScroll: true });
  }, [open, position]);

  useEffect(() => {
    if (!open) return;
    const outside = (event: PointerEvent) => {
      const target = event.target as Node;
      if (list.current?.contains(target) || trigger.current?.contains(target)) return;
      close(false);
    };
    const resize = () => close(false);
    const scroll = (event: Event) => {
      if (list.current?.contains(event.target as Node)) return;
      position();
    };
    document.addEventListener("pointerdown", outside, true);
    window.addEventListener("resize", resize);
    window.addEventListener("scroll", scroll, true);
    return () => {
      document.removeEventListener("pointerdown", outside, true);
      window.removeEventListener("resize", resize);
      window.removeEventListener("scroll", scroll, true);
    };
  }, [open, close, position]);

  useEffect(() => {
    if (!open || active < 0) return;
    list.current
      ?.querySelector(`[data-index="${active}"]`)
      ?.scrollIntoView({ block: "nearest" });
  }, [open, active]);

  function pick(index: number) {
    const option = options[index];
    if (!option || !choosable(option) || !isChoice(option)) return;
    close(true);
    if (option.value !== value) onChange(option.value);
  }
  function move(step: number, from = active) {
    let i = from;
    for (let n = 0; n < options.length; n++) {
      i = (i + step + options.length) % options.length;
      if (choosable(options[i])) return setActive(i);
    }
  }
  function onTriggerKey(event: ReactKeyboardEvent) {
    if (["ArrowDown", "ArrowUp", "Enter", " "].includes(event.key)) {
      event.preventDefault();
      show();
    }
  }
  function onListKey(event: ReactKeyboardEvent) {
    const key = event.key;
    if (key === "ArrowDown") move(1);
    else if (key === "ArrowUp") move(-1);
    else if (key === "Home") move(1, -1);
    else if (key === "End") move(-1, options.length);
    else if (key === "Enter" || key === " ") pick(active);
    else if (key === "Escape") close(true);
    else if (key === "Tab") {
      close(false);
      return;
    } else if (key.length === 1 && /\S/.test(key)) {
      const now = Date.now();
      typed.current = {
        text: (now - typed.current.at > 700 ? "" : typed.current.text) + key.toLowerCase(),
        at: now,
      };
      const i = options.findIndex(
        (o) => choosable(o) && isChoice(o) && o.label.toLowerCase().startsWith(typed.current.text),
      );
      if (i >= 0) setActive(i);
    } else return;
    event.preventDefault();
    event.stopPropagation();
  }

  const listId = `${id}-list`;
  const menu = open
    ? createPortal(
        <>
          {sheet && (
            <div className="dd-backdrop" aria-hidden="true" onPointerDown={() => close(true)} />
          )}
          <div
            ref={list}
            id={listId}
            role="listbox"
            tabIndex={-1}
            aria-label={name || title}
            aria-activedescendant={active >= 0 ? `${id}-${active}` : undefined}
            className={`dd-menu${sheet ? " sheet" : ""}${up ? " up" : ""}${variant === "bar" ? " on-dark" : ""}`}
            style={sheet ? undefined : place}
            onKeyDown={onListKey}
          >
            {sheet && (
              <div className="dd-sheet-head">
                <span className="dd-grab" aria-hidden="true" />
                <strong>{title || label || ariaLabel}</strong>
              </div>
            )}
            {options.map((option, index) =>
              "separator" in option ? (
                <div key={`s${index}`} className="dd-separator" role="separator" />
              ) : "group" in option ? (
                <div key={`g${index}`} className="dd-group" role="presentation">
                  {option.group}
                </div>
              ) : (
                <div
                  key={option.value}
                  id={`${id}-${index}`}
                  data-index={index}
                  role="option"
                  aria-selected={option.value === value}
                  aria-disabled={option.disabled || undefined}
                  className={`dd-option${index === active ? " active" : ""}${option.danger ? " danger" : ""}`}
                  onPointerMove={() => choosable(option) && index !== active && setActive(index)}
                  onPointerDown={(event) => event.preventDefault()}
                  onClick={() => pick(index)}
                >
                  <span className="dd-mark" aria-hidden="true">
                    {option.value === value ? (
                      <Check size={14} strokeWidth={3} />
                    ) : option.dot ? (
                      <i className={`dot ${option.dot}`} />
                    ) : null}
                  </span>
                  <span className="dd-text">
                    <span>{option.label}</span>
                    {option.hint && <small>{option.hint}</small>}
                  </span>
                  {option.count !== undefined ? (
                    <span className="dd-count num">{option.count.toLocaleString()}</span>
                  ) : (
                    <span />
                  )}
                </div>
              ),
            )}
          </div>
        </>,
        // In full screen only that element shows: the menu goes inside it.
        (document.fullscreenElement instanceof HTMLVideoElement
          ? null
          : document.fullscreenElement) || document.body,
      )
    : null;

  return (
    <>
      <button
        ref={trigger}
        type="button"
        className={`dd dd-${variant} ${className}`}
        data-value={value}
        aria-haspopup="listbox"
        aria-expanded={open}
        aria-controls={open ? listId : undefined}
        aria-label={name ? `${name}: ${shown}` : undefined}
        disabled={disabled}
        onClick={() => (open ? close(true) : show())}
        onKeyDown={onTriggerKey}
      >
        {icon}
        {label && <span className="dd-label">{label}</span>}
        <span className="dd-value">
          {current?.dot && <i className={`dot ${current.dot}`} aria-hidden="true" />}
          <span>{shown}</span>
        </span>
        <ChevronDown className="dd-chevron" size={16} strokeWidth={2.5} aria-hidden="true" />
      </button>
      {menu}
    </>
  );
}

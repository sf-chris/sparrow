import { useEffect, useRef, useState, type RefObject } from "react";
import { ArrowUp, Check } from "lucide-react";
import { api, post } from "./api";
import { Cover } from "./ui";

export type Card = {
  key: string;
  media_type: "movie" | "tv";
  tmdb_id: number;
  title: string;
  year: string;
  poster_url?: string | null;
};
type Item = {
  id: string;
  kind: "shelf" | "more" | "out" | "mood" | "words" | "save";
  label: string;
  value?: string;
  card?: Card;
};
type Turn = {
  who: "you" | "sparrow";
  text: string;
  titles?: Card[];
  choices?: string[];
  proposal?: { items: Item[]; saved?: string[] };
  failed?: boolean;
};
export type Guide = {
  turns: Turn[];
  state: "idle" | "running" | "waiting";
  ready: boolean;
  why: string;
};
type Reply = { text?: string; picked?: string[]; none?: boolean };

const STARTERS = [
  "Something new to try",
  "More like what I love",
  "A change of mood",
  "Less of something",
];
const KINDS: Record<Item["kind"], string> = {
  shelf: "New shelf",
  more: "More",
  out: "Keep out",
  mood: "Mood",
  words: "In your words",
  save: "To your list",
};

/** One conversation with the Taste guide: what was said, a reply, a save. */
export function useGuide<T>(onSaved: (picks: T) => void) {
  const [guide, setGuide] = useState<Guide>();
  const [error, setError] = useState("");
  const load = () =>
    api<Guide>("/recommendations/guide").then(setGuide, (e) => setError((e as Error).message));
  useEffect(() => {
    void load();
  }, []);
  // While it answers, look again shortly.
  useEffect(() => {
    if (guide?.state !== "running") return;
    const timer = window.setTimeout(load, 900);
    return () => clearTimeout(timer);
  }, [guide]);
  function send(reply: Reply) {
    if (!guide || guide.state === "running") return;
    const asked = [...guide.turns].reverse().find((turn) => turn.who === "sparrow");
    const mine: Turn = reply.none
      ? { who: "you", text: "None of these" }
      : reply.picked
        ? { who: "you", text: "", titles: asked?.titles?.filter((c) => reply.picked?.includes(c.key)) }
        : { who: "you", text: reply.text?.trim() || "" };
    setGuide({ ...guide, state: "running", turns: [...guide.turns, mine] });
    setError("");
    post<Guide>("/recommendations/guide", reply).then(setGuide, (e) => {
      setError((e as Error).message);
      void load();
    });
  }
  function save(keep: string[]) {
    post<{ guide: Guide; picks: T }>("/recommendations/guide/save", { keep }).then(
      (answer) => {
        setGuide(answer.guide);
        onSaved(answer.picks);
      },
      (e) => setError((e as Error).message),
    );
  }
  function restart() {
    setError("");
    api<Guide>("/recommendations/guide", { method: "DELETE" }).then(setGuide, (e) =>
      setError((e as Error).message),
    );
  }
  return { guide, error, send, save, restart };
}
export type Talk = ReturnType<typeof useGuide>;

/** The conversation: Sparrow asks with titles to choose from or a few
 *  choices, and ends with changes to save. Only its latest question can be
 *  answered; the box below always takes words. */
export function TalkView({
  talk,
  composer,
}: {
  talk: Talk;
  composer: RefObject<HTMLInputElement>;
}) {
  const { guide, error, send, save } = talk;
  const end = useRef<HTMLDivElement>(null);
  useEffect(() => {
    end.current?.scrollIntoView({ block: "end" });
  }, [guide?.turns.length, guide?.state]);
  if (!guide) return error ? <p className="talk-error">{error}</p> : null;
  if (!guide.ready && !guide.turns.length)
    return <p className="muted talk-off">{guide.why}</p>;
  const open = guide.state !== "running";
  const last = guide.turns.length - 1;
  return (
    <div className="talk" role="log" aria-live="polite" aria-label="Talking it through">
      {guide.turns.length === 0 && (
        <div className="talk-turn sparrow">
          <p className="talk-says">What are you after lately?</p>
          <div className="talk-choices">
            {STARTERS.map((text) => (
              <button key={text} type="button" className="taste-chip" onClick={() => send({ text })}>
                {text}
              </button>
            ))}
          </div>
        </div>
      )}
      {guide.turns.map((turn, index) =>
        turn.who === "you" ? (
          <div className="talk-turn you" key={index}>
            {turn.titles && turn.titles.length > 0 && (
              <ul className="talk-thumbs" aria-label="You picked">
                {turn.titles.map((card) => (
                  <li key={card.key}>
                    <Cover title={card.title} src={card.poster_url || undefined} />
                    <span className="sr-only">{card.title}</span>
                  </li>
                ))}
              </ul>
            )}
            {turn.text && <p className="talk-says">{turn.text}</p>}
          </div>
        ) : (
          <SparrowTurn
            key={index}
            turn={turn}
            active={open && index === last}
            onSend={send}
            onSave={save}
            onNotQuite={() => composer.current?.focus()}
          />
        ),
      )}
      {guide.state === "running" && (
        <p className="talk-typing">
          <span aria-hidden="true" />
          <span aria-hidden="true" />
          <span aria-hidden="true" />
          <span className="sr-only">Sparrow is thinking</span>
        </p>
      )}
      {error && <p className="talk-error">{error}</p>}
      <div ref={end} />
    </div>
  );
}

function SparrowTurn({
  turn,
  active,
  onSend,
  onSave,
  onNotQuite,
}: {
  turn: Turn;
  active: boolean;
  onSend: (reply: Reply) => void;
  onSave: (keep: string[]) => void;
  onNotQuite: () => void;
}) {
  return (
    <div className={`talk-turn sparrow ${turn.failed ? "failed" : ""}`}>
      <p className="talk-says">{turn.text}</p>
      {turn.titles &&
        (active ? (
          <PickTitles titles={turn.titles} onSend={onSend} />
        ) : (
          <ul className="talk-thumbs" aria-label="Shown">
            {turn.titles.map((card) => (
              <li key={card.key}>
                <Cover title={card.title} src={card.poster_url || undefined} />
                <span className="sr-only">{card.title}</span>
              </li>
            ))}
          </ul>
        ))}
      {turn.choices && active && (
        <div className="talk-choices">
          {turn.choices.map((choice) => (
            <button key={choice} type="button" className="taste-chip" onClick={() => onSend({ text: choice })}>
              {choice}
            </button>
          ))}
          <button type="button" className="taste-chip talk-none" onClick={() => onSend({ none: true })}>
            None of these
          </button>
        </div>
      )}
      {turn.proposal && (
        <Proposal proposal={turn.proposal} active={active} onSave={onSave} onNotQuite={onNotQuite} />
      )}
    </div>
  );
}

/** A few titles: tap the ones that appeal, or none of them. */
function PickTitles({ titles, onSend }: { titles: Card[]; onSend: (reply: Reply) => void }) {
  const [picked, setPicked] = useState<string[]>([]);
  return (
    <>
      <ul className="talk-titles">
        {titles.map((card) => {
          const on = picked.includes(card.key);
          return (
            <li key={card.key}>
              <button
                type="button"
                className="talk-title"
                aria-pressed={on}
                onClick={() =>
                  setPicked(on ? picked.filter((key) => key !== card.key) : [...picked, card.key])
                }
              >
                <span className="talk-cover">
                  <Cover title={card.title} src={card.poster_url || undefined} />
                  {on && (
                    <span className="talk-check" aria-hidden="true">
                      <Check size={15} strokeWidth={3} />
                    </span>
                  )}
                </span>
                <span className="talk-name">{card.title}</span>
                <span className="talk-year">
                  {[card.year, card.media_type === "tv" ? "Series" : ""].filter(Boolean).join(" · ")}
                </span>
              </button>
            </li>
          );
        })}
      </ul>
      <div className="talk-actions">
        <button
          type="button"
          className="btn primary"
          disabled={!picked.length}
          onClick={() => onSend({ picked })}
        >
          {picked.length > 1 ? `These ${picked.length}` : picked.length ? "This one" : "Tap any that appeal"}
        </button>
        <button type="button" className="btn" onClick={() => onSend({ none: true })}>
          None of these
        </button>
      </div>
    </>
  );
}

/** What it would change: each can be left out before saving. */
function Proposal({
  proposal,
  active,
  onSave,
  onNotQuite,
}: {
  proposal: NonNullable<Turn["proposal"]>;
  active: boolean;
  onSave: (keep: string[]) => void;
  onNotQuite: () => void;
}) {
  const [keep, setKeep] = useState(proposal.items.map((item) => item.id));
  const saved = proposal.saved;
  const live = active && !saved;
  return (
    <div className="talk-proposal">
      <ul>
        {proposal.items.map((item) => (
          <li key={item.id} className={saved && !saved.includes(item.id) ? "left-out" : undefined}>
            <label>
              <input
                type="checkbox"
                checked={saved ? saved.includes(item.id) : keep.includes(item.id)}
                disabled={!live}
                onChange={(event) =>
                  setKeep(
                    event.target.checked ? [...keep, item.id] : keep.filter((id) => id !== item.id),
                  )
                }
              />
              <span className="talk-kind">{KINDS[item.kind]}</span>
              <span className="talk-label">{item.label}</span>
            </label>
          </li>
        ))}
      </ul>
      {live && (
        <div className="talk-actions">
          <button type="button" className="btn primary" disabled={!keep.length} onClick={() => onSave(keep)}>
            Save
          </button>
          <button type="button" className="btn" onClick={onNotQuite}>
            Not quite
          </button>
        </div>
      )}
    </div>
  );
}

/** Words for Sparrow, at the foot of the sheet. */
export function TalkComposer({
  talk,
  input,
  onClose,
}: {
  talk: Talk;
  input: RefObject<HTMLInputElement>;
  onClose: () => void;
}) {
  const [text, setText] = useState("");
  const { guide } = talk;
  if (!guide?.ready)
    return (
      <button type="button" className="btn" onClick={onClose}>
        Close
      </button>
    );
  const busy = guide.state === "running";
  return (
    <form
      className="talk-composer"
      onSubmit={(event) => {
        event.preventDefault();
        if (busy || text.trim().length < 2) return;
        talk.send({ text });
        setText("");
      }}
    >
      <label className="sr-only" htmlFor="talk-input">
        Tell Sparrow
      </label>
      <input
        id="talk-input"
        ref={input}
        maxLength={400}
        autoComplete="off"
        placeholder={guide.turns.length ? "Reply" : "I want to get into Hong Kong films"}
        value={text}
        onChange={(event) => setText(event.target.value)}
      />
      <button
        type="submit"
        className="btn primary talk-send"
        aria-label="Send"
        disabled={busy || text.trim().length < 2}
      >
        <ArrowUp size={18} strokeWidth={2.75} />
      </button>
    </form>
  );
}

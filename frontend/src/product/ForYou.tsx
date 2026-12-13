import { useEffect, useRef, useState } from "react";
import { Link, useLocation } from "react-router-dom";
import {
  Bookmark,
  Check,
  ChevronLeft,
  ChevronRight,
  Pencil,
  RefreshCw,
  ThumbsDown,
  ThumbsUp,
  X,
} from "lucide-react";
import { api, post } from "./api";
import { Tick } from "./Brand";
import { KEYS } from "./Keys";
import { Bar, Cover, Dialog } from "./ui";
import { TalkComposer, TalkView, useGuide } from "./TasteTalk";
import { useSaved } from "./saved";

export type Pick = {
  key: string;
  media_type: "movie" | "tv";
  tmdb_id: number;
  title: string;
  year: string;
  poster_url?: string | null;
  reason: string;
  in_library: boolean;
  score?: number;
  feel?: string;
  dials?: Record<string, number>;
};
type Shelf = {
  id: string;
  title: string;
  kind: string;
  titles: Pick[];
  theme?: string | null;
};
type Watched = Omit<Pick, "reason" | "in_library"> & { item_id: string };
type Cadence = "daily" | "3days" | "weekly" | "fortnightly" | "manual" | "off";
type Kinds = "both" | "movie" | "tv";
export type Verdict =
  | "dismiss"
  | "seen"
  | "liked"
  | "disliked"
  | "want"
  | "watching"
  | "dropped"
  | "clear"
  | "remove";
export type Reason = "" | "slow" | "dark" | "violent" | "scary" | "silly";
type Settings = { cadence: Cadence; kinds: Kinds; together: string[] };
type Stated = { more?: string[]; out?: string[]; moods?: string[] };
type Typed = { id: string; text: string; name: string; ready: boolean };
type Person = { id: string; name: string; together: boolean; mutual: boolean };
type Picks = {
  titles: Pick[];
  shelves: Shelf[];
  context: { short?: Pick[]; binge?: Pick[] };
  rate: Watched[];
  persona: string;
  tone: string[];
  note: string;
  stated?: Stated;
  usual?: { moods?: string[]; genres?: string[] };
  genres?: string[];
  prompts: Typed[];
  settings: Settings;
  state: "new" | "running" | "ready";
  cold: boolean;
  limited: boolean;
  message: string;
  setup?: { catalogue: boolean; model: boolean; admin: boolean };
};

const put = <T,>(path: string, body: unknown) =>
  api<T>(path, { method: "PUT", body: JSON.stringify(body) });
const kindName = (pick: { year: string; media_type: string }) =>
  [pick.year, pick.media_type === "tv" ? "Series" : "Film"]
    .filter(Boolean)
    .join(" · ");

// Why someone didn't like a title: each moves one of the dials For you
// reads. Not for me (unwatched) can't be too slow.
export const REASONS: [Reason, string][] = [
  ["slow", "Too slow"],
  ["dark", "Too dark"],
  ["violent", "Too violent"],
  ["scary", "Too scary"],
  ["silly", "Too silly"],
];

/* Which rows get looked at and opened, sent a few at a time. */
type RowEvent = { shelf: string; kind: string; action: "seen" | "open" };
const queue: RowEvent[] = [];
const sent = new Set<string>();
let timer = 0;
function flush() {
  timer = 0;
  if (!queue.length) return;
  const events = queue.splice(0, queue.length);
  void fetch("/api/v1/recommendations/events", {
    method: "POST",
    keepalive: true,
    credentials: "same-origin",
    headers: { "Content-Type": "application/json", "X-Sparrow-Request": "1" },
    body: JSON.stringify({ events }),
  }).catch(() => undefined);
}
export function track(event: RowEvent) {
  const mark = `${event.action}:${event.shelf}`;
  if (sent.has(mark)) return;
  sent.add(mark);
  queue.push(event);
  if (!timer) timer = window.setTimeout(flush, 4000);
}
if (typeof window !== "undefined")
  window.addEventListener("pagehide", flush);

/** For you: top picks from what this person watches, shelves around their
 *  taste (and past it), their own shelves, rows for watching together and
 *  the titles they watched lately to say whether they liked. Fresh on their
 *  schedule. */
/** `row`: the picks as one row that scrolls sideways (the home page), not
 *  two rows of covers. */
export default function ForYou({
  owned,
  row = false,
  fresh = false,
  title = "For you",
}: {
  owned: Set<string>;
  row?: boolean;
  /** Only titles that aren't here (Home shows what's here in its own row). */
  fresh?: boolean;
  title?: string;
}) {
  const [data, setData] = useState<Picks>();
  const [error, setError] = useState("");
  const [hidden, setHidden] = useState<Set<string>>(new Set());
  const [editing, setEditing] = useState(false);
  const running = data?.state === "running";

  const load = () =>
    api<Picks>("/recommendations").then(
      (next) => {
        setData(next);
        setError("");
      },
      (e) => setError((e as Error).message),
    );
  useEffect(() => {
    void load();
  }, []);
  // While new picks are being chosen, look again every few seconds.
  useEffect(() => {
    if (!running) return;
    const timer = window.setTimeout(load, 3000);
    return () => clearTimeout(timer);
  }, [data]);

  function act(promise: Promise<Picks>) {
    promise.then(
      (next) => {
        setData(next);
        setError("");
      },
      (e) => setError((e as Error).message),
    );
  }
  function settle(change: Partial<Settings>) {
    if (!data) return;
    const settings = { ...data.settings, ...change };
    setData({ ...data, settings });
    act(put<Picks>("/recommendations/settings", settings));
  }
  function say(
    title: { key: string; media_type: string; tmdb_id: number },
    verdict: Verdict,
    reason: Reason = "",
  ) {
    setHidden((was) => new Set(was).add(title.key));
    act(
      post<Picks>("/recommendations/feedback", {
        media_type: title.media_type,
        tmdb_id: title.tmdb_id,
        verdict,
        reason,
      }),
    );
  }

  if (!data) return error ? <p className="muted for-you-note">{error}</p> : null;
  if (data.setup && !data.setup.catalogue)
    return (
      <section className="for-you" aria-labelledby="for-you">
        <Bar id="for-you" title={title} />
        <Setup admin={data.setup.admin} />
      </section>
    );
  const { cadence, kinds } = data.settings;
  const keep = (pick: Pick) =>
    !hidden.has(pick.key) &&
    (kinds === "both" || pick.media_type === kinds) &&
    !(fresh && (pick.in_library || owned.has(`${pick.media_type}:${pick.tmdb_id}`)));
  const titles = data.titles.filter(keep);
  const shelves = (data.shelves || [])
    .map((shelf) => ({ ...shelf, titles: shelf.titles.filter(keep) }))
    .filter((shelf) => shelf.titles.length >= (fresh ? 3 : 1));
  const rate = (data.rate || []).filter((title) => !hidden.has(title.key));
  const moment = forNow(data.context || {});
  const momentTitles = moment ? moment.titles.filter(keep) : [];
  const note =
    cadence === "off"
      ? "Off. Choose how often for picks from what you watch."
      : error ||
        data.message ||
        (data.limited
          ? "Simpler picks until next month: this month’s For you allowance is used."
          : "");
  const on = cadence !== "off";
  const card = (pick: Pick, shelf?: { id: string; kind: string }) => (
    <PickCard
      key={pick.key}
      pick={pick}
      owned={owned}
      onSay={(verdict, reason) => say(pick, verdict, reason)}
      onOpen={shelf ? () => track({ shelf: shelf.id, kind: shelf.kind, action: "open" }) : undefined}
    />
  );
  const rows = shelves.map((shelf) => (
    <Row
      key={shelf.id}
      id={`shelf-${shelf.id}`}
      title={shelf.title}
      all={shelf.theme ? `/for-you/${shelf.theme}` : undefined}
      track={{ shelf: shelf.id, kind: shelf.kind }}
    >
      {shelf.titles.map((pick) => card(pick, shelf))}
    </Row>
  ));
  if (moment && momentTitles.length >= 5)
    rows.splice(
      Math.min(1, rows.length),
      0,
      <Row
        key="moment"
        id="shelf-moment"
        title={moment.title}
        track={{ shelf: `context:${moment.id}`, kind: "context" }}
      >
        {momentTitles.map((pick) =>
          card(pick, { id: `context:${moment.id}`, kind: "context" }),
        )}
      </Row>,
    );
  return (
    <section className="for-you" aria-labelledby="for-you" aria-busy={running}>
      <Bar id="for-you" title={title}>
        {running && <span className="bar-note">Choosing…</span>}
        {on && (
          <select
            className="bar-select"
            aria-label="Show"
            value={kinds}
            onChange={(event) => settle({ kinds: event.target.value as Kinds })}
          >
            <option value="both">All</option>
            <option value="movie">Films</option>
            <option value="tv">Series</option>
          </select>
        )}
        <select
          className="bar-select"
          aria-label="New picks"
          title="How often new picks arrive"
          value={cadence}
          onChange={(event) =>
            settle({ cadence: event.target.value as Cadence })
          }
        >
          <option value="daily">Daily</option>
          <option value="3days">Every 3 days</option>
          <option value="weekly">Weekly</option>
          <option value="fortnightly">Every 2 weeks</option>
          <option value="manual">When I ask</option>
          <option value="off">Off</option>
        </select>
        {on && (
          <button
            type="button"
            className="icon-btn for-you-refresh"
            aria-label="New picks now"
            title="New picks now"
            disabled={running}
            onClick={() => act(post<Picks>("/recommendations/refresh"))}
          >
            <RefreshCw
              size={16}
              strokeWidth={2.5}
              className={running ? "spin" : undefined}
            />
          </button>
        )}
      </Bar>
      {on && (data.persona || data.cold) && (
        <div className="for-you-taste">
          <p className="for-you-persona">
            {data.cold ? (
              <>
                Popular this week. Say what you’ve seen and liked, or{" "}
                <Link to="/your-list">bring your list</Link>, and these become yours.
              </>
            ) : (
              data.persona
            )}
          </p>
          {!data.cold && (
            <div className="tone-words">
              {data.tone?.length > 0 && (
                <ul aria-label="Your moods">
                  {data.tone.map((word) => (
                    <li key={word}>{word}</li>
                  ))}
                </ul>
              )}
              <button
                type="button"
                className="taste-edit"
                aria-haspopup="dialog"
                onClick={() => setEditing(!editing)}
              >
                <Pencil size={13} strokeWidth={2.5} />
                Your taste
              </button>
            </div>
          )}
        </div>
      )}
      {editing && (
        <TasteSheet data={data} act={act} settle={settle} onClose={() => setEditing(false)} />
      )}
      {on && data.setup && !data.setup.model && <ModelNote admin={data.setup.admin} />}
      {note && <p className="muted for-you-note">{note}</p>}
      {on && titles.length > 0 && (
        <ul className={row ? "shelf-row for-you-row" : "covers for-you-picks"}>
          {titles.map((pick) => (
            <PickCard
              key={pick.key}
              pick={pick}
              owned={owned}
              reason
              onSay={(verdict, reason) => say(pick, verdict, reason)}
              onOpen={() => track({ shelf: "top", kind: "top", action: "open" })}
            />
          ))}
        </ul>
      )}
      {on && running && !titles.length && (
        <p className="muted for-you-note">Choosing your picks…</p>
      )}
      {on && rate.length > 0 && (
        <Row id="for-you-rate" title="What did you think?" track={{ shelf: "rate", kind: "rate" }}>
          {rate.map((title) => (
            <RateCard key={title.key} title={title} onSay={(v, r) => say(title, v, r)} />
          ))}
        </Row>
      )}
      {on && rows}
    </section>
  );
}

/** No catalogue yet: For you can't work without TMDB. Steps to connect it,
 *  for whoever can (administrators add keys in Connections). */
function Setup({ admin }: { admin: boolean }) {
  const tmdb = KEYS.find((key) => key.name === "tmdb_api_key")!;
  return (
    <div className="for-you-setup">
      <h3>Connect the film catalogue</h3>
      <p>
        For you, search and title pages read films and series from TMDB. It’s free
        for personal use.
      </p>
      <ol>
        <li>
          Make an account at{" "}
          <a href="https://www.themoviedb.org/signup" target="_blank" rel="noreferrer">
            themoviedb.org
          </a>
          .
        </li>
        <li>
          Ask for an API key in{" "}
          <a href={tmdb.href} target="_blank" rel="noreferrer">
            Settings → API
          </a>{" "}
          (Developer, personal use).
        </li>
        <li>
          {admin ? (
            <>
              Paste the API key in <Link to="/settings/server">Connections</Link>.
            </>
          ) : (
            "Ask whoever runs Sparrow to paste it in Connections."
          )}
        </li>
      </ol>
      <p className="muted">
        Then add a Z.ai key too, for picks chosen with reasons. Without one,
        Sparrow chooses them itself.
      </p>
    </div>
  );
}

/** A catalogue but no model: For you works (Sparrow's code chooses); a Z.ai
 *  key adds picks chosen with reasons, shelves you describe and next
 *  interests. Dismissed for good in this browser. */
function ModelNote({ admin }: { admin: boolean }) {
  const remember = "sparrow.for-you.model-note";
  const [hidden, setHidden] = useState(() => {
    try {
      return localStorage.getItem(remember) === "hidden";
    } catch {
      return false;
    }
  });
  const [open, setOpen] = useState(false);
  if (hidden) return null;
  const zai = KEYS.find((key) => key.name === "glm_api_key")!;
  function hide() {
    setHidden(true);
    try {
      localStorage.setItem(remember, "hidden");
    } catch {
      // the note just comes back next time
    }
  }
  return (
    <div className="for-you-model">
      <p>
        Sparrow chooses these itself. Add a Z.ai key for picks chosen with reasons
        and shelves you describe.{" "}
        <button type="button" className="link" aria-expanded={open} onClick={() => setOpen(!open)}>
          How
        </button>
      </p>
      <button type="button" className="icon-btn" aria-label="Hide this" title="Hide this" onClick={hide}>
        <X size={14} strokeWidth={2.5} />
      </button>
      {open && (
        <ol>
          <li>
            Sign up at{" "}
            <a href="https://z.ai" target="_blank" rel="noreferrer">
              z.ai
            </a>{" "}
            and add a little credit (a set costs about 6¢).
          </li>
          <li>
            Make a key on the{" "}
            <a href={zai.href} target="_blank" rel="noreferrer">
              API keys page
            </a>
            .
          </li>
          <li>
            {admin ? (
              <>
                Paste it in <Link to="/settings/server">Connections</Link>.
              </>
            ) : (
              "Ask whoever runs Sparrow to paste it in Connections."
            )}
          </li>
        </ol>
      )}
    </div>
  );
}

/** The moment's row, by this browser's clock: a series to get into at the
 *  weekend (Friday evening to Sunday), something short otherwise. */
function forNow(context: Picks["context"]) {
  const now = new Date();
  const day = now.getDay();
  const weekend = day === 6 || day === 0 || (day === 5 && now.getHours() >= 17);
  if (weekend && context.binge?.length)
    return { id: "binge", title: "A series for the weekend", titles: context.binge };
  if (context.short?.length)
    return {
      id: "short",
      title: now.getHours() >= 17 ? "Something short tonight" : "Something short",
      titles: context.short,
    };
  return null;
}

/** Moods in the words people choose by, each one way along a title's dial.
 *  Opposites share a dial (Dark, Light-hearted): choosing one drops the other. */
export const MOODS: [string, string, number][] = [
  ["Feel-good", "comfort", 1],
  ["Funny", "funny", 1],
  ["Light-hearted", "dark", -1],
  ["Dark", "dark", 1],
  ["Gripping", "tension", 1],
  ["Mind-bending", "twisty", 1],
  ["Moving", "emotion", 1],
  ["Romantic", "romance", 1],
  ["Scary", "scary", 1],
  ["Epic", "spectacle", 1],
  ["Fast-paced", "pace", 1],
  ["Slow-burn", "pace", -1],
  ["Thought-provoking", "challenge", 1],
  ["Easy watch", "challenge", -1],
];
const dialOf = (mood: string) => MOODS.find(([name]) => name === mood)?.[1];

const KEEP_OUT: [string, string][] = [
  ["gore", "Gore"],
  ["scary", "Anything scary"],
  ["bleak", "Bleak endings"],
];

/** Your taste: talked through with Sparrow (titles to choose from, then
 *  changes to save), or set by hand (genres more of or kept out, moods,
 *  your own words, shelves of your own, rows for watching with someone).
 *  A modal on a computer, a screen of its own on a phone. */
function TasteSheet({
  data,
  act,
  settle,
  onClose,
}: {
  data: Picks;
  act: (promise: Promise<Picks>) => void;
  settle: (change: Partial<Settings>) => void;
  onClose: () => void;
}) {
  const stated = data.stated || {};
  const [more, setMore] = useState<string[]>(stated.more || []);
  const [out, setOut] = useState<string[]>(stated.out || []);
  const [moods, setMoods] = useState<string[]>(stated.moods || []);
  const [note, setNote] = useState(data.note || "");
  const [mode, setMode] = useState<"talk" | "set">("talk");
  const composer = useRef<HTMLInputElement>(null);
  // What the conversation saves shows in the page, and here.
  const talk = useGuide<Picks>((picks) => {
    act(Promise.resolve(picks));
    setMore(picks.stated?.more || []);
    setOut(picks.stated?.out || []);
    setMoods(picks.stated?.moods || []);
    setNote(picks.note || "");
  });
  const guide = talk.guide;
  useEffect(() => {
    if (guide && !guide.ready && !guide.turns.length) setMode("set");
  }, [guide?.ready]);
  const [shelf, setShelf] = useState("");
  const [adding, setAdding] = useState<string[]>([]);
  const [removing, setRemoving] = useState<string[]>([]);
  const [people, setPeople] = useState<Person[]>([]);
  const [together, setTogether] = useState<string[]>(data.settings.together || []);
  useEffect(() => {
    api<{ people: Person[] }>("/recommendations/people")
      .then((answer) => setPeople(answer.people))
      .catch(() => setPeople([]));
  }, []);
  const usual = data.usual?.genres || [];
  const usualMoods = data.usual?.moods || [];
  const genres = [...usual, ...(data.genres || []).filter((g) => !usual.includes(g))];
  const kept = data.prompts.filter((p) => !removing.includes(p.id));
  const room = 5 - kept.length - adding.length;
  function addShelf() {
    const text = shelf.trim();
    if (text.length < 3 || room <= 0) return;
    setAdding([...adding, text]);
    setShelf("");
  }
  function save() {
    act(
      put<Picks>("/recommendations/taste", {
        note,
        more,
        out,
        moods,
        add: [...adding, ...(shelf.trim().length >= 3 && room > 0 ? [shelf.trim()] : [])],
        remove: removing,
      }),
    );
    const before = data.settings.together || [];
    if (together.length !== before.length || together.some((id) => !before.includes(id)))
      settle({ together });
    onClose();
  }
  return (
    <Dialog
      title="Your taste"
      full
      onClose={onClose}
      footer={
        mode === "talk" ? (
          <TalkComposer talk={talk} input={composer} onClose={onClose} />
        ) : (
          <>
            <button type="button" className="btn" onClick={onClose}>
              Cancel
            </button>
            <button type="button" className="btn primary" onClick={save}>
              Save
            </button>
          </>
        )
      }
    >
      <div className="taste-tabs">
        <div role="tablist" aria-label="Your taste">
          {(
            [
              ["talk", "Talk it through"],
              ["set", "Set it yourself"],
            ] as const
          ).map(([value, label]) => (
            <button
              key={value}
              type="button"
              role="tab"
              id={`taste-tab-${value}`}
              aria-selected={mode === value}
              aria-controls={`taste-panel-${value}`}
              onClick={() => setMode(value)}
            >
              {label}
            </button>
          ))}
        </div>
        {mode === "talk" && guide && guide.turns.length > 0 && guide.state !== "running" && (
          <button type="button" className="link taste-restart" onClick={talk.restart}>
            Start over
          </button>
        )}
      </div>
      {mode === "talk" ? (
        <div role="tabpanel" id="taste-panel-talk" aria-labelledby="taste-tab-talk">
          <TalkView talk={talk} composer={composer} />
        </div>
      ) : (
      <div className="taste-sheet" role="tabpanel" id="taste-panel-set" aria-labelledby="taste-tab-set">
        <div role="group" aria-labelledby="taste-genres">
          <h3 id="taste-genres">Genres</h3>
          <p className="muted taste-hint">
            {usual.length > 0 && <>You watch most: {usual.slice(0, 3).join(", ")}. </>}
            Tap for more, again to keep out.
          </p>
          <div className="taste-chips">
            {genres.map((g) => {
              const state = more.includes(g) ? "more" : out.includes(g) ? "out" : "";
              return (
                <button
                  type="button"
                  key={g}
                  className="taste-chip"
                  data-state={state || undefined}
                  aria-label={state === "more" ? `${g}: more of` : state === "out" ? `${g}: keep out` : g}
                  onClick={() => {
                    // Neither → more of → keep out → neither.
                    if (state === "more") {
                      setMore(more.filter((v) => v !== g));
                      setOut([...out, g]);
                    } else if (state === "out") setOut(out.filter((v) => v !== g));
                    else setMore([...more, g]);
                  }}
                >
                  {state === "more" && <Check size={13} strokeWidth={3} aria-hidden="true" />}
                  {state === "out" && <X size={13} strokeWidth={3} aria-hidden="true" />}
                  {g}
                </button>
              );
            })}
          </div>
        </div>
        <div role="group" aria-labelledby="taste-out">
          <h3 id="taste-out">Keep out</h3>
          <div className="taste-chips">
            {KEEP_OUT.map(([value, label]) => (
              <button
                type="button"
                key={value}
                className="taste-chip"
                data-state={out.includes(value) ? "out" : undefined}
                aria-pressed={out.includes(value)}
                onClick={() =>
                  setOut(out.includes(value) ? out.filter((v) => v !== value) : [...out, value])
                }
              >
                {out.includes(value) && <X size={13} strokeWidth={3} aria-hidden="true" />}
                {label}
              </button>
            ))}
          </div>
        </div>
        <div role="group" aria-labelledby="taste-mood">
          <h3 id="taste-mood">Moods</h3>
          <p className="muted taste-hint">
            {usualMoods.length > 0 && <>You usually watch {usualMoods.join(", ").toLowerCase()}. </>}
            Tap for more of it.
          </p>
          <div className="taste-chips">
            {MOODS.filter(([mood]) => mood !== "Scary" || !out.includes("scary")).map(([mood, dial]) => {
              const on = moods.includes(mood);
              return (
                <button
                  type="button"
                  key={mood}
                  className="taste-chip"
                  data-state={on ? "more" : undefined}
                  aria-pressed={on}
                  onClick={() =>
                    // One mood per dial: Light-hearted replaces Dark.
                    setMoods(on ? moods.filter((m) => m !== mood) : [...moods.filter((m) => dialOf(m) !== dial), mood])
                  }
                >
                  {on && <Check size={13} strokeWidth={3} aria-hidden="true" />}
                  {mood}
                </button>
              );
            })}
          </div>
        </div>
        <div role="group" aria-labelledby="taste-words">
          <h3 id="taste-words">
            <label htmlFor="taste-note">In your words</label>
          </h3>
          <textarea
            id="taste-note"
            rows={2}
            maxLength={400}
            placeholder="More heists, fewer cop shows."
            value={note}
            onChange={(event) => setNote(event.target.value)}
          />
        </div>
        <div role="group" aria-labelledby="taste-shelves">
          <h3 id="taste-shelves">
            <label htmlFor="taste-shelf">Shelves of your own</label>
          </h3>
          <div className="taste-add">
            <input
              id="taste-shelf"
              maxLength={120}
              placeholder={room > 0 ? "Something for a rainy Sunday" : "Five is the most"}
              value={shelf}
              disabled={room <= 0}
              onChange={(event) => setShelf(event.target.value)}
              onKeyDown={(event) => {
                if (event.key === "Enter") {
                  event.preventDefault();
                  addShelf();
                }
              }}
            />
            <button type="button" className="btn" disabled={shelf.trim().length < 3 || room <= 0} onClick={addShelf}>
              Add
            </button>
          </div>
          {kept.length + adding.length > 0 && (
            <ul className="taste-shelves" aria-label="Your shelves">
              {kept.map((typed) => (
                <li key={typed.id}>
                  <span>{typed.name || typed.text}</span>
                  {!typed.ready && <span className="muted"> · making it</span>}
                  <button
                    type="button"
                    aria-label={`Remove ${typed.name || typed.text}`}
                    onClick={() => setRemoving([...removing, typed.id])}
                  >
                    <X size={13} strokeWidth={3} />
                  </button>
                </li>
              ))}
              {adding.map((text) => (
                <li key={text}>
                  <span>{text}</span>
                  <button
                    type="button"
                    aria-label={`Remove ${text}`}
                    onClick={() => setAdding(adding.filter((t) => t !== text))}
                  >
                    <X size={13} strokeWidth={3} />
                  </button>
                </li>
              ))}
            </ul>
          )}
        </div>
        {people.length > 0 && (
          <div role="group" aria-labelledby="taste-people">
            <h3 id="taste-people">Rows for watching with</h3>
            <div className="taste-people">
              {people.map((person) => (
                <label key={person.id}>
                  <input
                    type="checkbox"
                    checked={together.includes(person.id)}
                    onChange={(event) =>
                      setTogether(
                        event.target.checked
                          ? [...together, person.id]
                          : together.filter((id) => id !== person.id),
                      )
                    }
                  />
                  {person.name}
                  {together.includes(person.id) && !person.mutual && (
                    <span className="muted"> · when they choose you too</span>
                  )}
                </label>
              ))}
            </div>
          </div>
        )}
      </div>
      )}
    </Dialog>
  );
}

/** Why not? A tap that moves one dial, or skip. */
function Why({
  title,
  question,
  skip,
  onAnswer,
}: {
  title: string;
  question: string;
  skip: Reason[];
  onAnswer: (reason: Reason) => void;
}) {
  return (
    <span className="pick-ask why" role="group" aria-label={`${question} ${title}`}>
      <span className="pick-ask-q">{question}</span>
      {REASONS.filter(([reason]) => !skip.includes(reason)).map(([reason, label]) => (
        <button
          key={reason}
          type="button"
          className="why-chip"
          onClick={() => onAnswer(reason)}
        >
          {label}
        </button>
      ))}
      <button type="button" className="pick-skip" onClick={() => onAnswer("")}>
        Skip
      </button>
    </span>
  );
}

function RateCard({
  title,
  onSay,
}: {
  title: Watched;
  onSay: (verdict: Verdict, reason: Reason) => void;
}) {
  const [why, setWhy] = useState(false);
  return (
    <li className={`rate pick ${why ? "asking" : ""}`}>
      <Link className="cover-card" to={`/title/${title.media_type}/${title.tmdb_id}`}>
        <span className="cover-wrap">
          <Cover title={title.title} src={title.poster_url || undefined} />
        </span>
        <span className="cover-title">{title.title}</span>
      </Link>
      {why ? (
        <Why
          title={title.title}
          question="Why not?"
          skip={[]}
          onAnswer={(reason) => onSay("disliked", reason)}
        />
      ) : (
        <span className="rate-actions">
          <button
            type="button"
            className="rate-action"
            aria-label={`Liked ${title.title}`}
            title="Liked it"
            onClick={() => onSay("liked", "")}
          >
            <ThumbsUp size={17} strokeWidth={2.25} />
          </button>
          <button
            type="button"
            className="rate-action"
            aria-label={`Didn’t like ${title.title}`}
            title="Didn’t like it"
            onClick={() => setWhy(true)}
          >
            <ThumbsDown size={17} strokeWidth={2.25} />
          </button>
        </span>
      )}
    </li>
  );
}

/** A named row of covers that scrolls sideways, with arrows for a mouse
 *  and, when it has a theme page, a link to all of it. */
export function Row({
  id,
  title,
  all,
  track: tracked,
  children,
}: {
  id: string;
  title: string;
  all?: string;
  track?: { shelf: string; kind: string };
  children: React.ReactNode;
}) {
  const list = useRef<HTMLUListElement>(null);
  const section = useRef<HTMLElement>(null);
  const [ends, setEnds] = useState({ start: true, end: false });
  const measure = () => {
    const el = list.current;
    if (!el) return;
    setEnds({
      start: el.scrollLeft < 8,
      end: el.scrollLeft + el.clientWidth > el.scrollWidth - 8,
    });
  };
  useEffect(() => {
    measure();
    window.addEventListener("resize", measure);
    return () => window.removeEventListener("resize", measure);
  }, []);
  // Seen once at least half of it has been on screen.
  useEffect(() => {
    const el = section.current;
    if (!el || !tracked || typeof IntersectionObserver === "undefined") return;
    const observer = new IntersectionObserver(
      (entries) => {
        if (entries.some((entry) => entry.isIntersecting)) {
          track({ ...tracked, action: "seen" });
          observer.disconnect();
        }
      },
      { threshold: 0.5 },
    );
    observer.observe(el);
    return () => observer.disconnect();
  }, [tracked?.shelf]);
  // A page at a time: the covers in view plus the gap before the next.
  const move = (direction: number) => {
    const el = list.current;
    if (!el) return;
    const gap = parseFloat(getComputedStyle(el).columnGap) || 0;
    el.scrollBy({ left: direction * (el.clientWidth + gap), behavior: "smooth" });
  };
  return (
    <section className="shelf" aria-labelledby={id} ref={section}>
      <div className="shelf-head">
        <h3 id={id}>
          {all ? (
            <Link to={all} className="shelf-link">
              {title}
              <ChevronRight size={20} strokeWidth={2.75} aria-hidden="true" />
            </Link>
          ) : (
            title
          )}
        </h3>
        <span className="shelf-end">
          {all && (
            <Link to={all} className="shelf-all" aria-label={`See all: ${title}`}>
              See all
            </Link>
          )}
          {!(ends.start && ends.end) && (
            <span className="shelf-arrows">
              <button
                type="button"
                className="shelf-arrow"
                aria-label={`Back: ${title}`}
                disabled={ends.start}
                onClick={() => move(-1)}
              >
                <ChevronLeft size={18} strokeWidth={2.5} />
              </button>
              <button
                type="button"
                className="shelf-arrow"
                aria-label={`More: ${title}`}
                disabled={ends.end}
                onClick={() => move(1)}
              >
                <ChevronRight size={18} strokeWidth={2.5} />
              </button>
            </span>
          )}
        </span>
      </div>
      <ul className="shelf-row" ref={list} onScroll={measure}>
        {children}
      </ul>
    </section>
  );
}

/** One recommended title. Save keeps it on your list (nothing downloads);
 *  Seen it asks whether they liked it; Not for me and a thumbs-down ask why,
 *  then take it away. */
export function PickCard({
  pick,
  owned,
  reason = false,
  tick = true,
  onSay,
  onOpen,
}: {
  pick: Pick;
  owned: Set<string>;
  reason?: boolean;
  /** Mark titles already here (not where everything shown is here). */
  tick?: boolean;
  onSay: (verdict: Verdict, reason: Reason) => void;
  onOpen?: () => void;
}) {
  const location = useLocation();
  const [asking, setAsking] = useState<"" | "liked" | "why-not" | "why-disliked">("");
  const { isSaved, toggle } = useSaved();
  const here =
    pick.in_library || owned.has(`${pick.media_type}:${pick.tmdb_id}`);
  const saved = !here && isSaved(pick);
  return (
    <li className={`pick ${asking ? "asking" : ""} ${saved ? "saved" : ""}`}>
      <Link
        className="cover-card"
        data-nav
        to={`/title/${pick.media_type}/${pick.tmdb_id}`}
        state={{ from: location.pathname + location.search }}
        title={reason ? undefined : pick.feel || pick.reason}
        onClick={onOpen}
      >
        <span className="cover-wrap">
          <Cover title={pick.title} src={pick.poster_url || undefined} />
        </span>
        <span className="cover-title">
          {pick.title}
          {here && tick && (
            <span className="owned" title="In your collection">
              <Tick />
              <span className="sr-only">In your collection</span>
            </span>
          )}
        </span>
        <span className="meta num">{kindName(pick)}</span>
        {reason && <span className="pick-reason">{pick.reason}</span>}
      </Link>
      {asking === "liked" ? (
        <span className="pick-ask" role="group" aria-label={`Did you like ${pick.title}?`}>
          <span className="pick-ask-q">Liked it?</span>
          <button
            type="button"
            className="pick-action"
            aria-label={`Liked ${pick.title}`}
            title="Liked it"
            onClick={() => onSay("liked", "")}
          >
            <ThumbsUp size={15} strokeWidth={2.5} />
          </button>
          <button
            type="button"
            className="pick-action"
            aria-label={`Didn’t like ${pick.title}`}
            title="Didn’t like it"
            onClick={() => setAsking("why-disliked")}
          >
            <ThumbsDown size={15} strokeWidth={2.5} />
          </button>
          <button
            type="button"
            className="pick-skip"
            onClick={() => onSay("seen", "")}
          >
            Skip
          </button>
        </span>
      ) : asking === "why-disliked" ? (
        <Why
          title={pick.title}
          question="Why not?"
          skip={[]}
          onAnswer={(why) => onSay("disliked", why)}
        />
      ) : asking === "why-not" ? (
        <Why
          title={pick.title}
          question="Not for you because…"
          skip={["slow"]}
          onAnswer={(why) => onSay("dismiss", why)}
        />
      ) : (
        <span className="pick-actions">
          <button
            type="button"
            className="pick-action"
            aria-label={`Seen ${pick.title}`}
            title="Seen it"
            onClick={() => setAsking("liked")}
          >
            <Check size={15} strokeWidth={3} />
          </button>
          <button
            type="button"
            className="pick-action"
            aria-label={`Not for me: ${pick.title}`}
            title="Not for me"
            onClick={() => setAsking("why-not")}
          >
            <X size={15} strokeWidth={3} />
          </button>
          {!here && <SaveButton title={pick.title} saved={saved} onToggle={() => toggle(pick)} />}
        </span>
      )}
    </li>
  );
}

/** Save to your list, or take it off: a bookmark, filled once saved. */
export function SaveButton({
  title,
  saved,
  onToggle,
  className = "pick-action",
}: {
  title: string;
  saved: boolean;
  onToggle: () => void;
  className?: string;
}) {
  return (
    <button
      type="button"
      className={`${className} save-action`}
      aria-pressed={saved}
      aria-label={`Save ${title} to your list`}
      title={saved ? "On your list. Tap to take it off" : "Save to your list (nothing downloads)"}
      onClick={onToggle}
    >
      <Bookmark size={15} strokeWidth={2.5} fill={saved ? "currentColor" : "none"} />
    </button>
  );
}

/** On a title: save it to watch, and did you like it? A bookmark and two
 *  quiet thumbs beside the ⓘ, apart: Loved and To watch is a rewatch.
 *  Pressing one again takes it away. A thumbs-down asks why, in a word. */
export function Liked({
  mediaType,
  tmdbId,
  title,
}: {
  mediaType: "movie" | "tv";
  tmdbId: number;
  title: string;
}) {
  const [verdict, setVerdict] = useState<string>();
  const [rating, setRating] = useState("");
  const [why, setWhy] = useState(false);
  useEffect(() => {
    api<{ verdict: string; rating?: string }>(`/recommendations/verdict/${mediaType}/${tmdbId}`)
      .then((answer) => {
        setVerdict(answer.verdict);
        setRating(answer.rating || "");
      })
      .catch(() => setVerdict(""));
  }, [mediaType, tmdbId]);
  if (verdict === undefined) return null;
  function send(chosen: string, reason: Reason, undo: () => void) {
    post("/recommendations/feedback", {
      media_type: mediaType,
      tmdb_id: tmdbId,
      verdict: chosen,
      reason,
    }).catch(undo);
  }
  function save() {
    const was = verdict;
    const on = verdict !== "want";
    setVerdict(on ? "want" : "");
    send(on ? "want" : "clear", "", () => setVerdict(was));
  }
  function rate(next: "liked" | "disliked", reason: Reason = "") {
    const was = rating;
    const chosen = rating === next && !reason ? "unrate" : next;
    setRating(chosen === "unrate" ? "" : chosen);
    setWhy(chosen === "disliked" && !reason);
    send(chosen, reason, () => setRating(was));
  }
  return (
    <>
      <button
        className={`icon-button liked ${verdict === "want" ? "on" : ""}`}
        aria-pressed={verdict === "want"}
        aria-label={`Save ${title} to your list`}
        title={verdict === "want" ? "On your list" : "Save to your list (nothing downloads)"}
        onClick={save}
      >
        <Bookmark size={18} strokeWidth={2} fill={verdict === "want" ? "currentColor" : "none"} />
      </button>
      <button
        className={`icon-button liked ${rating === "liked" ? "on" : ""}`}
        aria-pressed={rating === "liked"}
        aria-label={`Liked ${title}`}
        title={rating === "liked" ? "You liked this" : "Liked it"}
        onClick={() => rate("liked")}
      >
        <ThumbsUp
          size={18}
          strokeWidth={2}
          fill={rating === "liked" ? "currentColor" : "none"}
        />
      </button>
      <button
        className={`icon-button liked ${rating === "disliked" ? "on" : ""}`}
        aria-pressed={rating === "disliked"}
        aria-label={`Didn’t like ${title}`}
        title={rating === "disliked" ? "You didn’t like this" : "Didn’t like it"}
        onClick={() => rate("disliked")}
      >
        <ThumbsDown
          size={18}
          strokeWidth={2}
          fill={rating === "disliked" ? "currentColor" : "none"}
        />
      </button>
      {why && (
        <span className="hero-why" role="group" aria-label={`Why not ${title}?`}>
          {REASONS.map(([reason, label]) => (
            <button
              key={reason}
              type="button"
              className="why-chip"
              onClick={() => rate("disliked", reason)}
            >
              {label}
            </button>
          ))}
        </span>
      )}
    </>
  );
}

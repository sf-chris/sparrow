# Sparrow — Design Philosophy & System

> This document supersedes all previous design directions, including the Code
> World Model (CWM) and the deterministic curator/planner pipeline. Both have
> been removed. The retained regex release-name parse is an advisory tool,
> never a decision-maker.

Updated product direction, 2026-09-09: the owner accepted the product review
and added agentic discovery, subtitle/audio synchronisation, mobile use,
accounts and guided self-hosting as core requirements. The owner subsequently
parked all TV/Emby/casting work and the setup agent. On 2026-11-26 the owner
made the phone as a remote, casting to a TV (AirPlay, then Chromecast) and an
opt-in Sparrow Connect service current work
([issue #38](https://github.com/sf-chris/sparrow/issues/38)). On 2026-12-15
the owner made Sparrow's own Android TV app current (`android-tv/`: a phone in
any browser sends to it, for a TV an iPhone can't cast to); Emby, other native
TV apps and the setup agent stay parked. Read
[docs/PRODUCT_PLAN.md](docs/PRODUCT_PLAN.md) and [ROADMAP.md](ROADMAP.md) for the
current target and acceptance criteria. The implementation and its measured checks are recorded in
[docs/IMPLEMENTATION.md](docs/IMPLEMENTATION.md). Household accounts, browser
playback, personal collection care and built-in subtitle preparation now exist.
Physical Windows and device/provider validation remain explicit release gates;
the external access wizard is deferred with stage 7.

---

## Philosophy

**1. An agent is an LLM in a tool-use loop. Nothing else qualifies.**
An agent, in this codebase, means a model with a tool
belt that observes, reasons, acts, checks its own work, and iterates until the
job meets spec — across hours or days, hibernating and waking on events.
Deterministic workers, scoring functions, and "LLM escalation points" are not
agents and must never be presented as such. They are plumbing or tools.

**2. Agents handle judgement; built-in processing handles predictable work.**
Discovery, acquisition and curation retain tool-using agents for uncertain
choices. Subtitle inspection, retrieval, alignment and validation run through
supported automatic operations under the resolved policy. A verification agent
reviews evidence and representative samples, investigates ambiguity and requests
repairs. Reuse selected bundled/vendored components with provenance and tests;
the owner should not have to operate separate subtitle applications. Agents
cannot override measured facts, permissions or resource guardrails.

Subtitle acceptance means watchability: the track works, matches the actual
movie/episode and follows the voice without sustained offset or drift. Dialogue
meaning establishes correspondence; minor translation differences or a few
seconds of uncertainty do not block a supported timing pass. Preserve usable
captions rather than rewriting them to satisfy a recogniser.

**3. Verify reality; never trust names.**
Torrent names lie. Filenames lie. The system trusts only: TMDB (what episodes
exist, runtimes, air dates), torrent file listings (what a torrent actually
contains), and ffprobe (what a file actually is — resolution, codec,
duration). Every consequential decision is checked against one of these before
it counts. A 23-minute file cannot be a 58-minute episode. A 40 MB "1080p" is
a fake. `S01.COMPLETE` is season one, and the way you know is by looking
inside it.

**4. The job is a contract against TMDB.**
A user request becomes a spec: exactly these episodes (per TMDB), this quality
window (preferred + minimum), this audio preference, this urgency. A job is
done when the library inventory provably matches the spec — not when a
download finishes, not when a status field flips. Urgency is a first-class
input: "tonight" trades quality for swarm health; "whenever" holds out for the
preferred tier.

**Preference inheritance.** Admin onboarding establishes system defaults;
users see those defaults at first sign-in and may keep or override them in
personal Settings. A shared resolver applies personal/request choices within
admin policy, records the effective values and their sources, and supplies the
same contract to agents, tools and UI. Active work changes only through explicit
intent revisions; current hard limits remain enforceable.

**5. Watching is the product; the journal explains the work.**
Lead with Play, Resume, exact request scope, personal progress and useful
recovery actions. Agents write plain-language progress notes explaining what
they checked, why they are waiting and what happens next. Those notes support
the title and request experience. No hashes, seeders, codecs or release names
on primary surfaces. Existing-media playback and controls must work without a
model call.

**6. Memory is notes, not code.**
Agents read and write plain memory files scoped to the requesting person (per show and across their titles): which query
phrasing worked for this title, which release groups are reliable, which are
fakes, how this tracker behaves. The next job starts with the last job's
lessons in context. This is what the CWM was reaching for — learning as data,
not self-modifying source code.

**7. Persistence with self-awareness, not unbounded thrash.**
Agents are relentless — they do not give up because one search wave missed.
But they can see their own spend (turns, queries, dollars) and are expected to
act like adults: when content genuinely isn't out there, conclude that, write
it down, and hibernate on a trigger (an air date, a timer, new activity) —
never spin forever, never hammer an indexer into rate-limiting the user's IP.

**8. Everyday outcomes first, expert depth behind them.**
Fast search, poster cards and precisely labelled requests with visible profile
defaults. Quality/audio/urgency controls are available when useful. Play,
Resume, subtitle repair and setup must work in phone and desktop browsers.
Agent work is inspectable and normally unattended, with a clear
request for user input when authority or an unresolved choice requires it.

---

## The system

### Discovery Agent and instant title suggestions

The discovery flow is a genuine tool-using agent: interpret a request,
query catalogue and owned media, inspect results, resolve ambiguity and refine
with the user. Return poster cards and structured title/edition, episode scope,
language and monitoring intent. Explicit user action or existing authority
creates a job; search content cannot authorise acquisition. Keep fast direct
title suggestions alongside the richer agent flow.

`discovery.py` implements the new flow on the existing persistent tool runtime.
Fast suggestions come from `title_index.py`, with no model call: an in-memory
index of the catalogue's well-known titles (films with 10+ votes, series with
5+, and the year's new, upcoming and trending titles), stored in the data
folder as `titles.sqlite3`. It builds itself once a TMDB key is set, refreshes
new titles daily and everything weekly, and answers every keystroke in
milliseconds. Each query word must match a title word exactly, as the start of
the word being typed, or within a small typo allowance (none under four
letters, one to seven, two from eight); ranking is how well known the title is,
less a step per typo. When nothing matches cleanly, the page follows up with
TMDB's own search, and the titles it finds are remembered in the index.

Find also reads people, studios, genres, years, languages and subjects from
what was typed (`title_concepts.py`), with no model and no embeddings: a
vocabulary of the catalogue's own names, matched word by word with the same
typo allowance, and the best readings of the query shown as sections. Every
section and the titles block is scored on one scale (how well known its best
titles are, plus how good the reading is, less its typos), so "studio ghibli"
opens with the studio's films, Totoro well before its anniversary concert,
while "1917" opens with the film. An exact year comes first and the rest of
its decade below. Facts come from TMDB in the background (`title_facts.py`)
and are refetched when TMDB says a title changed. For someone with a taste in
For you, their genres, subjects, people, decades, languages and history
reorder each section's titles by a capped amount: it never adds a title, and
what was typed still decides what shows. The weights are set by hand and
tuned on a benchmark of what people type (`tests/evals/find_bench.py`), with
a third of the cases held out. The current
runtime enforces cancellation, persistence, cost and tool-access contracts.
The SDK migration decision and remaining live evaluation are recorded in
`docs/IMPLEMENTATION.md`; a package change is conditional on demonstrated parity.

### For you — the Recommender

Find shows each person a set of picks before they type, and shelves under
them. Their taste is worked out from what they do (finished, still watching,
sampled, abandoned, requested, followed) and what they say (Liked it / Didn't
like it on a title, on a pick after Seen it, or in What did you think? for
titles they watched lately; Not for me; and why, in a tap: too slow, too
dark, too violent, too scary, too silly), newer counting more, grouped into
strands so one interest never fills the set, and read in moods: every title
has a profile written once by the cheap model (thirteen dials such as how
dark, fast, demanding and funny it is, with subject and vibe tags), so taste
is also the dials someone keeps to. Your taste is a conversation rather than
a blank box: the Taste guide (an agent) answers "I want to get into Hong Kong
films" with a few real titles to tap, one per strand, goes deeper into the
ones picked, and proposes shelves and changes the person saves. By hand, it
is genres to see more of or keep out, gore, frights and bleak endings kept
out, and moods in the words people choose by (Feel-good, Funny, Gripping,
Mind-bending…), not one dark-to-light line; code holds to these with or
without the model. Their own words about their taste are
followed over what their history suggests. What someone says beats what
watching suggests: a thumbs-down outweighs having watched it all. Plumbing
gathers and scores candidates and builds candidate shelves (more like a
favourite, a strand, a director, a language, micro-genres that cross their
moods with their genres and subjects, award winners, new this year, already
in Sparrow, and rows that reach past the usual: what fans of their favourites
also watch outside their main genres, their mood in other genres, the next
interests the agent proposed last time, world cinema, popular this week),
each kept to the formats, ratings, register, calibre and limits the person
has; it makes zero decisions about what is shown. The Recommender agent, a
tool loop on the smart model at low effort, reads the taste and the
shortlist, explores where a strand is missing, describes rows of its own,
and saves a varied set with a short, true reason for each, five to eight
shelves in order with its own names, two to five next interests, a row for
each shelf the person typed, and a sentence about their taste. Its tools
refuse what it never inspected, what they already know, sets padded with
titles they have probably seen, shelf names that cite titles they haven't
watched, and a page of shelves with nothing that broadens their taste. Each
title shows once on the page; every row with a theme opens a theme page
(made with the set, read instantly) of top picks and rows by subject, kind,
mood, acclaim, era, length, language and maker. Two people who choose each
other get a row for watching together. Two rows on every page are Sparrow's
own and reach past the person on purpose: New releases from every genre that
they could well like, and Wildcards, the best loved of genres, languages and
decades they never watch, chosen afresh each set and never far darker or
more violent than what they choose; both move on daily without a model call,
and a habit binds only once five titles show it, so one download never
closes the page in. New
sets arrive on the person's schedule (daily to every two weeks, or only when
they ask), once enough has changed (three new things, or two weeks), only
once they've looked at the last one, and within the household's monthly For
you allowance; past it, sets are made in code until the month turns. Picks
authorise nothing: the title page is where a person asks for something.
Your list keeps titles a person loves, has seen or wants to watch without
downloading them (from a title page, pasted, or a Letterboxd or IMDb export),
so someone can bring their history over before they have the disk space for
it; it all shapes For you, loved and saved titles are in their guide marked
Saved, and nothing downloads until they ask. Before the
catalogue is connected For you shows the steps; without the model it works in
code and says how to add one.

### The Fetch Agent — one session per job

Owns a job from creation until the library matches the spec. Runs on the
smart model tier; wakes on events; hibernates between turns.

Tool belt:

| Tool | Purpose |
|---|---|
| `tmdb.*` | episode lists, runtimes, air dates, alternative/original titles |
| `tpb.search` | raw indexer results — unfiltered |
| `torrent.peek` | fetch a torrent's actual file listing before committing |
| `client.add / status / remove` | the torrent client |
| `inventory.read` | what the library already holds for this show |
| `journal.write` | plain-language reasoning trail, rendered in the UI |
| `memory.read / write` | per-show and global search playbooks |
| `wake.me` | schedule its own next turn; also woken by events |

Behavior — the way a smart human works: search, *read* the results, refine
queries (alt titles, romanizations, tag variants, per-episode probes), peek
inside promising packs to confirm they contain what the spec needs, weigh
downloadability against quality *per the job's urgency*, grab, get woken on
stall → kill and take the runner-up, get woken when files land, reconcile
inventory against spec, and either close the job or journal exactly why it's
waiting and when it will check again ("episodes 9–10 haven't aired — waking
Friday night").

Failure legibility is part of the contract: a dead torrent client is not an
exception to swallow, it's a state to reason about and journal in plain
English ("your download app is off — everything is ready the moment it's
back"), retrying cheaply until the plumbing recovers. Environmental failures
never blacklist candidates.

### The Media Agent — one session per landed download

Woken when files hit staging. Default cheap model tier, escalating itself to
the smart tier when genuinely confused.

Tool belt: `fs.list / probe / move / rename` (jailed — see guardrails),
`tmdb.*` (episode titles, artwork, dates, runtimes), `inventory.write`,
`journal.write`, `memory.read / write`.

Behavior: look at what *actually* arrived. Probe every file; match durations
against TMDB runtimes; detect samples, fakes, and junk; name to library
convention; place; pull episode titles, artwork, dates until the entry is
complete. Then report back to the Fetch Agent: "the pack claimed E01–E10 but
E07 is a corrupt sample — you are not done." That closed loop between the two
agents is what makes "unrelenting until it matches spec" real. On a verified
quality upgrade, it swaps the old file out — the only deletion it is ever
permitted inside the library.

### The Librarian — personal collection-care sessions

Cheap-tier sessions reason over each person's explicitly authorized subscription:
new aired episodes, selected seasons or backfill, with quality upgrades opt-in.
Deterministic checks gather changed metadata and verified collection facts;
unchanged or ineligible work makes no model calls. Tools enforce scope, revisions,
preferences and destination access before creating an acquisition request.
Existing copies are preserved when a better copy is published.

### Plumbing (not agents, not pretending to be)

A torrent-client poller, an event bus that wakes agent sessions
(`download_stalled`, `files_landed`, `client_recovered`, `episode_aired`,
timers), websockets to the UI, storage. Plumbing feeds agents and makes zero
decisions.

### The UI serves the collection and watching experience

- **Home / Discover**: Continue watching and next episodes, plus instant title
  suggestions, For you picks with their reasons, and agent-assisted discovery
  with exact request scope.
- **Title**: Play/Resume or the next useful request; actionable episodes;
  audio/subtitle preferences; progress, recovery and journal detail.
- **Activity**: active/blocked requests and their next actions, with sessions,
  usage and execution detail available to inspect.
- **Library**: find and curate owned/followed media, import with correction,
  understand availability and manage copies deliberately.
- **Settings / Sharing**: accounts, preferences, devices, storage and guided
  access. Dedicated Logs provides scoped operational history; account/security
  controls are separate. Technical diagnostics remain available without
  dominating normal use.

Phone responsiveness applies throughout. Casting from the phone is current work:
a playback session's signed cast link lets a TV that fetches the video itself
play it without the viewer's sign-in, ending with the session or the viewer's
access. TV/Emby integration and native TV applications are parked, as is the
setup agent. Guided setup and
predictable diagnostics remain core. Browser playback uses shared asset identity,
permissions and personal progress that future clients can reuse. Nodes provide
local processing and evidence.

---

## Guardrails (tool-layer, not agent-judgment)

- **Filesystem jail.** The Media Agent writes only inside staging and its own
  job's destination paths. Library deletions are permitted solely as
  verified upgrade-swaps. An agent's good judgment is not a substitute for a
  seatbelt on `rm`.
- **Visible budgets.** Agents see their own turn/query/dollar spend per job
  and are prompted to hibernate-with-trigger rather than thrash. Indexer
  calls are rate-limited at the tool layer.
- **Peek economics.** Fetching a torrent's file listing requires DHT metadata
  and can be slow on weak swarms. The agent chooses per candidate: healthy
  swarm → peek first; marginal swarm → grab, inspect, abandon if wrong.
- **Model tiering, per agent not per call.** Fetch runs smart (search judgment
  is the hard part). Media runs cheap and self-escalates (median job is
  renaming `S01E05.mkv`). Resolution layer is a single cheap call. Cheap
  where possible, smart where needed.

---

## What this explicitly replaces

- **The CWM** (self-evolving Python strategy file): executable paths removed. Learning now
  lives in agent memory notes.
- **The deterministic curator/planner/parser pipeline as decision-maker**:
  removed. The regex release-name parse remains as the scout's first guess and
  the `triage_parse` tool an agent may call on large result sets — its output
  is advisory, never final.
- **Status-machine "done"**: replaced by spec reconciliation. A job is
  complete when inventory matches the TMDB contract, verified, with metadata
  and artwork in place.

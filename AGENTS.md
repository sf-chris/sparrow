# Sparrow — Agent Instructions

Sparrow is a local media autopilot: the user says what they want to watch,
and the system finds it, downloads it, organises it into a clean library, and
keeps curating (filling gaps, upgrading quality) forever.

**Read DESIGN.md first.** It is the authority on architecture and philosophy.
For the current owner-approved target and acceptance criteria also read
`docs/PRODUCT_PLAN.md` and `ROADMAP.md`. The stage 1–6 implementation and measured
validation boundaries are in `docs/IMPLEMENTATION.md`; use `docs/PRODUCT_DESIGN.md`
for the shared interface contract. Stage 7 is excluded from the current work.
The short version: an agent is an LLM in a tool-use loop — nothing else
qualifies. Agents own uncertain discovery/acquisition/curation decisions and
quality review. Predictable subtitle processing runs automatically under resolved
policy; tools establish facts and enforce limits. Opt-in Sparrow Connect is
current work ([issue #38](https://github.com/sf-chris/sparrow/issues/38)).
Playing on a TV is AirPlay (on an iPhone, its full-screen player), Google
Cast from Chrome (`googleCast.ts`, on the secure address only), or Sparrow's
own TV app on an Android TV, Google TV or Fire TV (`android-tv/`, current since
15 December 2026 at the owner's request, for a parent's TV an iPhone can't
cast to): the TV shows a code, a phone connects it once, and from then on Play
on TV in any browser lists it and the phone is the remote (`screens.py`,
`tv_app.py`; installed from a laptop on the TV's network with
`/api/v1/tv/install.sh`). The setup agent, Emby and other native TV apps stay
parked, so don't treat retained TV option notes as active implementation
requirements. Follow the delivery sequence at the top of ROADMAP.md.

The agentic reliability phase, [issue #3](https://github.com/sf-chris/sparrow/issues/3),
closed on 26 November 2026. Its audit is [docs/AGENTIC_PLAN.md](docs/AGENTIC_PLAN.md);
what it delivered and left out is in
[the implementation ledger](docs/agentic-audit/IMPLEMENTATION.md).

## Architecture (v3 — agentic)

Everything new lives in `backend/agents/`:

- `models.py` — `Job` (a contract against TMDB: wanted episodes, quality
  window, audio, urgency), `AgentSession` (a persistent tool-loop with full
  message history), `JournalEntry`, `Event`, `Spend`.
- `glm_loop.py` — runs a session on Z.ai's GLM models (Chat Completions
  translation at the call boundary, preserved reasoning, JSON answers checked
  against their schema).
- `runtime.py` — the loop: wake on event → reason across tool calls →
  hibernate with a trigger or close. Handles persistence, crash repair,
  durable event acknowledgements/tool results, spend tracking and API retries.
- `tools.py` — the tool belt + guardrails. Filesystem jail (staging +
  library only), library deletion only via verified `upgrade_swap` (or
  withdrawing an unverified file the same request itself placed, unchanged),
  indexer rate limits, honest error text the agent can reason about (`ToolError`).
- `prompts.py` — the agents' standing orders. Philosophy → operating rules.
- `service.py` — `AgentService`: event routing, the plumbing poller
  (files_landed / download_stalled / client_recovered / timers), job
  lifecycle, boot recovery. Plumbing makes zero decisions.
- `store.py` — sqlite for jobs/journal/sessions and reasoning reservations;
  markdown memory is scoped to the requesting person.
- `evidence.py` — immutable oversized tool observations, atomic with invocation
  receipts; private session retrieval/listing and serialized storage quotas.
- `ledger.py` — the cost ledger: every model and tool call with its trigger,
  cost, facts and profile, plus every guardrail that acted; reports, timelines,
  exports, backfill and a model audit.
- `profiles.py` — one versioned profile per agent role: model, the effort
  actually sent, call/output bounds and prompt/tool versions.
  `python -m backend.agents.profiles` lists them.
- `escalation.py` — the escalated Fetch search's per-wave allowance.
- `scout.py`, `acquisition_review.py`, `release_match.py` — code search, judging
  and ranking of releases; the smart model's review of the cheap model's pick.
- `discovery.py` — persistent, scoped Discovery tool loop with inspected title
  proposals. Fast title suggestions remain alongside it; descriptions go
  to Discovery, never to a one-shot model call.
- `title_index.py` — Find's instant, typo-tolerant title search: an in-memory
  index of the catalogue's well-known titles kept in `titles.sqlite3`, built by
  itself once a TMDB key is set, refreshed daily (new, upcoming, trending) and
  weekly (everything). `/api/v1/suggest` answers from it; `more` asks the page
  for a `wide` follow-up through TMDB's search, whose titles it remembers.
  A well-known title also answers to its initials ("lotr", "bttf"), and titles
  found by name bring the rest of their film series when the words are in the
  series' name ("indiana" brings Raiders of the Lost Ark); the Library's
  search (`/api/v1/suggest/within`) does the same within someone's own titles.
  It also answers people, studios, genres, years and subjects as sections
  (`title_concepts.py`): "studio ghibli", "tom hanks", "war movies", "1980 sci
  fi" (the year 1980, then More 80s sci-fi), "korean thriller", "best war
  films", "meg ryan tom hanks". A vocabulary built from the facts (people with
  two or more credits or famous, studios grouped by name and brand, film
  series, subjects on five or more titles, written genres, languages,
  countries, decades and words like best or series) is matched against the
  query's words with the same typo allowance; the best readings become
  sections ranked on the titles' own fame scale, so a title named exactly
  stays first ("1917", "dune") and a section that mostly repeats the titles
  goes. Hand-set weights (`WEIGHTS`, `QUALITY`) are tuned on
  `tests/evals/find_bench.py`. Within a section, and among titles, each
  person's taste and history from For you (`PersonalSource`) reorders what's
  shown, capped so it never brings in a title from outside it or moves one
  named exactly. `GET /api/v1/suggest/section?key=&sort=` (for_you, popular,
  rating, newest) opens a section in full. No model call anywhere.
- `title_facts.py` — the facts behind those sections, in `title_facts.sqlite3`:
  each indexed title's genres, language, countries, studios, channels, film
  series, subjects, leading cast and makers (director, writer, author,
  composer; a series' creators, not its episode directors), fetched once in
  the background (best known first, about two hours for the whole index) and
  refetched when TMDB's daily changes list names it. Concepts are rebuilt as
  facts arrive; until there are any, Find is titles alone.
- `taste.py`, `recommendations.py`, `shelves.py`, `themes.py`, `title_profiles.py`,
  `list_import.py` — For you on Home, per person. The household's shelf and
  each person's list are separate things, shown on one page, the Library
  (`/library`; `/your-list` redirects to `/library?from=yours`): the home
  library (stored titles and what's coming, a house badge on each cover, "Home
  library" on each row; for people who can request, titles no longer stored
  too) is shared; their own titles (`recommendations.diary`, Yours) are theirs
  alone and exactly what For you reads, grey when not in the home library.
  Everything / Home library / Yours at the top of the Library chooses which
  (`from` = "" | home | yours; old `show=` addresses map onto it); Not for me
  titles that aren't here show only under that status. Tonight's To watch row
  holds their To watch titles, See all opening the Library at To watch, and
  Bring your list sits in the Library's toolbar (`BringList.tsx`,
  `/library?bring=1` opens it). Every title of theirs has a status (To watch,
  Watching, Watched, Dropped, Not for me) and, apart from it, a rating
  (Loved, Didn't like: Loved and To watch is a rewatch; Not for me and a
  rating replace each other), kept in one row (`put_mark`, `split_mark`;
  `unrate` takes the rating away, `clear` the status), and where it stands
  (stored, coming, asked for, not stored: grey covers, no words); a menu on
  each cover sets the status, a heart (Loved) and a broken heart (Didn't like)
  beside it the rating, the same controls (`Marks.tsx`) in the Library and on
  For you picks, or it comes off the list (`remove`, which also forgets earlier
  watches, requests and follows of it: someone else watched on their
  account). Watching in Sparrow adds titles by itself (finished: Watched; part
  way: Watching; a tenth or less and a month untouched: Dropped). Marks come
  from Loved (the heart), Seen and To watch (the bookmark on a title page or
  a search result, the menu on a For you or theme-page cover; a marked pick
  stays where it is), or a list brought over (pasted lines, a Letterboxd or IMDb export,
  matched in the catalogue in the background: an IMDb id exactly, else title
  and year); nothing downloads until they request it. A request is weak
  intent (as much as To watch) for 30 days, and never makes the person who
  requested a children's film look like a child; follows count while they
  last. People who can only watch get For you from what's stored (code only,
  no model, refreshed as they watch; `GET …/here`), never more grown-up than
  the ratings they already watch once three rated titles show it, as For you
  on their Home (New for you, for everyone else, leaves out what's here); in
  search and on a title page they Ask for a
  title that isn't here (`asks.py`): it shows under Asked for on
  administrators' Home, with Request and Not now, and closes by itself once
  requested or stored. Without a TMDB key For you shows the steps to connect
  it; without a Z.ai key it works in code and says how to add one. What each person watched (and how far),
  requested, follows, and said (Liked it / Didn't like it from a title, a pick
  or What did you think?; Not for me; and why: too slow, too dark, too violent,
  too scary, too silly) becomes their taste: weighted genres, themes, people,
  decades, languages, strands (true crime; nature; sport), moods (the dials
  they keep to) and limits from their reasons. Your taste (a modal on a
  computer, its own screen on a phone) opens on Talk it through: a short
  conversation with the **Taste guide** (`taste_guide.py`) that shows a few
  real titles to tap (one per strand of an idea) or a few choices, always with
  None of these, and ends by proposing changes they save, each of which can
  be left out: shelves of their own, genres, things kept out, moods, a line in
  their words, titles for their list. Set it yourself is the same by hand:
  genres tapped for more of or kept out, gore, frights and bleak endings kept
  out (limits on the dials), and moods in the words people choose by
  (Feel-good, Funny, Light-hearted or Dark, Gripping, Mind-bending, Moving,
  Romantic, Scary, Epic, Fast-paced or Slow-burn, Thought-provoking or Easy
  watch; each one way along a dial, opposites exclusive), with the ones they
  usually watch named; code applies these (`taste.apply_stated`), so they
  hold without the model. Their own words go to the agent as authoritative. A broken heart (Didn't like) outweighs
  watching; Not for me without watching counts for less. Every title has a
  profile (`title_profiles.py`): the **Cataloguer** (cheap model, twenty titles
  per structured call, about 9¢ per thousand titles) scores it once on thirteen
  dials (dark, pace, demanding, tension, violence, scary, funny, romance,
  emotion, ending, twisty, comfort, spectacle) with vibe, subject and setting
  tags and a line on how it feels; profiles are facts, shared by the household,
  within one daily allowance for the server, estimated from genres without a
  model. Awards come from Wikidata weekly (two bulk queries; nothing personal
  sent). On their schedule (Daily, Every 3 days, Weekly (the default), Every 2
  weeks, When I ask, Off), once they've done at least three new things since
  the last set (a series counts once), or two weeks on if anything changed,
  four regardless, and only once they've looked at the last set, plumbing
  gathers candidates (the catalogue's "more
  like this" for their favourites, their people's work, their genres, themes
  and languages, their mood in genres they don't watch, new releases, the next
  interests and typed shelves described as queries, unwatched titles already
  in Sparrow), profiles what the run needs (history first, then candidates),
  scores by genres, themes, people and tone, keeps a varied slate, and builds
  candidate shelves (`shelves.py`: more like a favourite, kept to titles that
  feel like it, a strand, a director, a language, micro-genres from their moods
  (`themes.py`: "Dark true stories", "Slow-burn crime series"), award winners,
  last time's next interests, new, already here, and rows past the usual: what
  fans of their favourites also watch outside their main genres, their mood in
  other genres, world cinema, popular this week; each kept to the formats,
  ratings, register, calibre and limits they have; a format or rating habit
  binds only after five titles show it, and with little to go on no genre
  fills more than half the set). Two rows are Sparrow's own on every page,
  third and sixth: New releases (the last eight months, films and series
  whatever their mix, in a genre they watch or their mood, within their
  habits, best fit first, at most three of a genre in ten) and Wildcards (the
  best rated of the well known in four genres, a language and a decade they
  never watch, chosen afresh each set and drawn toward genres whose usual feel
  suits them; never far darker, more violent or scarier than they choose;
  award winners first; six at most from one; a short pool filled from loved
  titles outside their genres found for other rows).
  Neither is ever more than their limits allow; each shows ten of a pool a
  day and is refound in code (no model) every three days someone looks. The household's For you allowance
  (household limits, $5 a month by default, Recommender and Cataloguer
  together) turns the model off until the next month once used; 0 keeps For
  you to code. The **Recommender** agent
  picks the set with a reason each, chooses and names five to eight shelves
  (or writes rows as descriptions with its row tool), proposes two to five
  next interests as queries, turns each shelf the person typed ("something for
  a rainy Sunday") into a row whose query is kept, and writes a sentence about
  their taste; its finish tool refuses titles it never saw, anything watched,
  requested or turned down, more than two they've probably seen, three by one
  director, reasons or shelf names that name a title they haven't watched,
  shelves with none that broadens, missing next interests and typed shelves
  without a row. Typed shelves and rows for two people who both chose each
  other ("For you and Sam") always show; the page adds something short (a
  weeknight) or a series for the weekend by the viewer's clock. Each title
  shows once on the page. Every row with a theme gets a theme page, built after
  the set and read instantly: top picks for the theme, then rows by subject,
  kind, mood, acclaim, era, length, language and maker, and the moods its
  titles differ on (Any, then up to five, the ones they usually watch marked);
  choosing one re-picks the top row from the whole page in the browser. Rows seen and opened are counted per person and kind
  and order the rows (sampled, so new kinds get a chance). No model key: the
  scored slate and the closest shelves (always one that broadens) show with
  plain names. Nothing watched yet: popular this week, with shelves of the best
  rated to say what they thought of; once they watch or mark something, the
  next time they look makes the set theirs.
  More at the bottom of Tonight (`more_rows.py`, `POST …/more`, code only, no
  model) adds four new rows a press within everything For you keeps to (like
  their favourites, their people, the last set's unshown shelves, their genres
  by decade, the best and classics by genre), titles not shown yet first, then
  what's been shown under new names, until it says nothing else suits them;
  people who can only watch get rows from what's stored.
  Picks authorise nothing; they open the title page. Catalogue answers and
  title profiles are cached in `taste.sqlite3`. `tests/evals/recommend_bench.py`
  runs eighteen synthetic viewers (common viewing habits) through it with
  checks read by code and a judge model.
- `curation.py` — personal subscriptions, versioned authority and changed-fact
  checks that wake the Librarian only for eligible work.
- `family.py` — people who see only the titles an administrator allows (a
  family's children). People › edit (or the invitation) sets Sees: Everything
  or Only titles you allow (`users.approved_only`, watch only; a change that
  leaves the field out keeps it). Allowed titles are `title_allowed` rows
  keyed like `accounts.title_key` ("movie:603", "tv:1399", or "item:<id>" for
  a stored title the catalogue doesn't know); a series is allowed whole.
  The one check is `Accounts.can_see` (storage scope, then allowed), used by
  `Catalogue.visible_item`, `Catalogue.assets` and `Catalogue.can_watch`
  (checked again between a stream's pieces, so taking a title away stops it
  playing), `recs.household` and `recs.requested`, the shelf and artwork; so
  the catalogue, title pages, playback, For you from what's here, More, the
  shelf, their list's "stored" and Find's "here" all leave the rest out, as
  if it weren't here, and they get Ask for it. A new download stays hidden
  from them until it's allowed. Settings › Family (`/settings/family`) lists
  each such person's open asks and the home library's titles (in their
  storage) with Allow per title, All / Allowed / Not allowed, search and
  Allow selected; a title page shows administrators "Who can watch" with each
  of them as a toggle and Allow for all. Their asks stay open until allowed:
  a stored or coming title is answered with Allow (`allow` on the ask, on
  Tonight, the Library and Family; `AskActions.tsx`), one not here with
  Request, and an administrator's request made after the ask allows it to
  them (`Asks.settle`). Unit tests: `tests/test_family.py`; browser:
  `tests/browser/kids.cjs`.
- `accounts.py`, `nodes.py`, `node_executor.py`, `catalogue.py`, `playback.py` —
  household preferences/permissions, durable portable storage and media delivery.
  Each playback session also has a signed cast link (`/api/v1/cast/…`) that a
  TV can fetch without a sign-in; it ends with the session, the sign-in that
  started it or the viewer's access. Its converted stream carries the chosen
  subtitle so AirPlay shows it. For Google Cast, `cast.tv` names what the TV
  plays (the MP4 itself, or `hls/tv.m3u8`, a listing with the codecs that
  Chromecast needs up front) and `cast.poster` the title's poster. Watch opens
  a session of the TV's own (`supported_video: ["h264"]`, the form every
  Chromecast plays; the converted stream if the TV refuses it), and its
  controls, subtitles and soundtrack then drive the TV; `googleCast.ts` keeps
  saving the TV's place (`claim: true` takes it back from a newer session the
  page opened) and Play here carries on in the browser from it. Chrome casts
  only from https pages, so at the server's own address the app offers Sparrow
  Connect's address (`secure_address` in auth status; `secure.ts` moves there
  signed in with a one-time device-link code). A browser that decodes the file's video
  (Watch reports H.264, HEVC, AV1) gets it copied as it is, cut at its own
  keyframes into fragmented MP4 with only the sound made stereo AAC-LC
  (`hls_cache.py`, mode `copy`); otherwise it converts, opening in 2-second
  pieces. Every stream's sound is stereo AAC-LC, never copied (an iPhone
  stalled on a copied 5.1 HE-AAC soundtrack), and levelled (`hls_cache.STEREO`:
  folded to stereo with the dialogue channel at full level, then EBU R128 to
  -16 LUFS with a narrower range; films sit near -24 LUFS and were very quiet
  on a TV). The same sound goes into both kinds of copy; changing it means
  counting the change in `node_executor.LOUDNESS`, and copies made before
  have only their sound made again (`playable._resound`, minutes, the picture
  kept). Copies carry no subtitles: Sparrow sends its own, and a TV playing a
  copy showed one the file marked "default" whatever the viewer chose. On the
  TV, the "Playing on" screen has the subtitle choice in reach, and
  `googleCast.ts` puts right a TV that hasn't shown what it was just asked
  (within 10 s); after that, a change made on the TV itself (its own
  Captions button) is the viewer's choice and the page follows it, and a
  page that rejoins reads the TV's subtitle, not the one it was sent. Leaving
  Watch while the TV plays keeps it playing: `TvMini.tsx` (in the shell) shows
  it in the corner on every other page (back to it, play/pause, stop on the
  TV, hide), and a page loaded meanwhile joins the TV (`resumeCast`, flagged
  in localStorage `sparrow.on-tv`). Back on Watch, the TV's soundtrack and
  subtitle become the page's choice. Changing soundtrack or format
  opens a new session while the current one plays on: `POST
  /playback/{id}/prepare` makes the piece where it starts, and only then does
  Watch hand over at the place reached (subtitle choice kept by language); a
  failure leaves the current stream playing and says why. Watch's watchdog
  asks `GET /playback/{id}/status` (open, pieces served, last error) when no
  picture arrives (12 s before the first, 20 s after) and starts again, says
  the error, or asks for the next form with `avoid` (`direct`, then `copy`,
  then `h264`, then converted); a form the browser was given and never showed is
  remembered for that codec on that browser for two weeks. A computer
  converts two videos at once and prepares eight streams of any kind. Once a
  file is in the library, the computer holding it makes a browser-ready MP4
  copy in its cache (`playable.py`: video copied, levelled AAC stereo first,
  then every soundtrack MP4 can carry as it is, +faststart) for direct play.
  Video that isn't H.264 also gets a stored H.264 copy (`make_universal`:
  ≤1080p 8-bit, keyframes every 2 s, every soundtrack levelled AAC stereo), encoded
  once at the lowest priority, one at a time, after the quick copies; a
  browser that can't decode the file's video plays it directly (first
  soundtrack) or copied into a stream from it (others), so a live
  conversion is the last resort. HDR is left to the live conversion. An
  update doesn't wait for an encode: it is stopped and asked for again.
  Opening a title calls `POST /assets/{id}/warm`, which reads the opening of
  what Play would start (waking its drive) and its keyframe index. Text
  subtitles inside library files are read out ahead of any play and kept
  (`embedded_subtitles.py`: the data folder's `subtitle-cache/`, keyed by the
  file's version, a small memory cache in front): the browser-ready copy's
  pass reads out every text track into small files beside the copy
  (`playable.subtitles`, fetched with ordinary reads); files with no copy,
  copies made before and the backfill are read out by the server's own pass
  (`index_pending`, every 10 minutes and after each copy), one file at a time
  per computer, every track in one pass where the computer can
  (`subtitle_batch`; computers not updated yet read one track a pass, so new
  files only); opening a title reads out the viewer's tracks if not kept yet.
  A play asking for a track that isn't kept reads it then, as the fallback,
  once however many ask; past 150 s it answers 503 with Retry-After, the read
  goes on and is kept, and Watch asks again. Whole-file reads on a computer
  (subtitles, keyframe index, copies) run at the lowest priority
  (`run_media(background=True)`: nice 19 and, on Linux, `ionice -c3`) beside
  the stream being watched, and a stream's read that fails or times out is
  asked twice more before the response is cut. The
  library file is never changed (`SPARROW_PLAYABLE_COPIES=off` stops both
  kinds of copy). Computers → Playback copies (`universal_copies` in the
  config, `GET /admin/playback-copies`) turns the H.264 copies off: the
  next pass removes them (`playable_remove`) and makes none.
- `screens.py`, `tv_app.py`, `apk_sign.py` — Sparrow's TV app (`android-tv/`:
  Kotlin, Media3's player, no web view). The app connects out to the server
  (`POST /api/v1/screen/start`, then a 25-second `GET /screen/wait` for
  commands, `POST /screen/state` reports; its own long key, no sign-in), shows
  a six-character code and a QR code for `/tv?code=`, and a signed-in phone
  connects it (`POST /screens/pair`, 15-minute single-use codes, limited
  tries). Play on TV lists the person's TVs (`GET /screens`); choosing one
  makes a session in the codecs the TV reported and `POST /screens/{id}/play`
  sends its cast links; pause, resume, seek, subtitle, mute and stop go to
  `/control`. The TV's reports save the place (claiming progress like a cast
  does) until the phone stops it. A foreground service keeps listening, and
  the app opens itself when something is sent (the install script grants
  that over adb). The server signs the app with its own key, made once in the
  data folder (`apk_sign.py`, APK Signature Scheme v2), so the image carries it
  unsigned (`/opt/sparrow/tv`, built by the Dockerfile's `tv-app` stage), and
  the app updates itself from `/api/v1/tv/app`. `googleCast.ts` drives either
  kind of TV through the same calls, so Watch's "Playing on" screen and the
  mini player work for both; Account lists TVs and forgets them.
- `content.py` — the household's shelf and what is stored for it. `GET
  /api/v1/shelf` lists what's coming (active requests in storage they can
  reach) and, for people who can request, kept titles no longer stored; the
  Library shows them in grey under Everything. `POST /items/{id}/remove-files` (administrators; `season` for one
  season) removes each file on its computer (`remove_media`: the exact
  checked version, its subtitle files, emptied folders, its playback
  copies), ends streams of it and keeps watch progress. A title with nothing
  left goes to `kept_titles` and leaves the collection, so a new request
  starts it afresh; a series keeps its other seasons and its inventory
  forgets the removed episodes. `DELETE /kept/{type}/{id}` takes a kept
  title off the list.
- `connect.py`, `acme.py` — Sparrow Connect on this server (Settings →
  Connections), off until an administrator turns it on. It registers with the
  shared service, gets its own certificate for `<id>.h.streamsparrow.com` by a
  DNS proof that Connect publishes (the key never leaves this server), serves
  HTTPS on `SPARROW_CONNECT_PORT`, and checks in so Connect calls back and
  verifies it before pointing the name here. Off forgets it everywhere. The
  shared service itself is `connect/` (FastAPI + Caddy), deployed separately;
  no video passes through it. Homes that can't open a port: issue #37.
- `computers.py` — each computer's jobs (Storage, Downloads, Subtitles; Playback
  follows Storage), remembered per computer and sent to it on every check-in,
  and their health in plain words with a fix. Placement and the Computers page
  read the same answer.
- `placement.py`, `moves.py` — where a request is kept (Automatic, pools, a
  person's storage or one disk) and, separately, which computer downloads it,
  pinned when it starts with a plain reason; verified copy-then-remove moves of
  a title between disks and computers, including moving a finished request from
  the computer that downloaded it to where it's kept. Between folders on one
  disk a move is a hard link (`link`, then a release that checks it's the same
  file), so nothing is copied.
- `found.py` — Found: every library folder is looked in by itself (on a change,
  first sight, every six hours, or the card's refresh button); a file seen unchanged on two
  looks ten minutes apart is named from its name, folders, TMDB and ffprobe's
  length, and added only when they agree on one title. The rest wait on the
  card's Found line for a person (Review). It replaces Import files; the
  `/admin/imports` routes stay for the Windows installer checks.
- `relocation.py` — changing a computer's library folder from its card: an empty
  or missing one just points elsewhere; "both" adds the new folder; "move" makes
  the new folder the library at once, puts the old one last (library folders are
  numbered by position), moves every title in it across with ordinary moves
  that stay out of the household's Moves list, and drops it once empty.
  Placement sends new titles, and choices of the old folder, to the new one.
- `node_update.py`, `release.py` — Sparrow Node updating itself, like spawnd: each
  check-in carries the current version and whether to take it (Update by itself,
  on by default, or Update); the node fetches `/api/v1/node/package.tar.gz`,
  proves it starts, swaps `app/` keeping `app.previous/`, restarts in place and
  rolls back when the new one can't start or reach the server within five
  minutes (`update.json` records where it is). `release.py` labels a version with
  its commit and date (`SPARROW_COMMIT`, `SPARROW_COMMIT_DATE` at image build).
- `folders.py`, `node_package.py`, `node_install/` — browsing and making folders
  inside a computer's own places (server or paired computer); the one-line
  setup command that installs, pairs and starts Sparrow Node, whose package is
  this server's code plus httpx. Its folders are then chosen from Sparrow.
- `subtitles.py`, `subtitle_worker.py` — built-in preparation of a playable
  track; `subtitle_evidence.py` (whole-soundtrack speech evidence on the storage
  node), `subtitle_sync.py` (measured timing and correction) and
  `subtitle_review.py` (page-by-page reviewer tools and approval gate).
- `speech_setup.py`, `speech_device.py` — the Subtitles job's speech engine. Speech
  work runs on the best computer with Subtitles on and ready (a working NVIDIA
  card first, then the one holding the file, then this server); another computer
  gets the soundtrack decoded where the file is (`subtitle_audio`) over the
  transfer path. A paired computer sets the engine up itself when the job is on
  (uv environment pinned from `speech_requirements.txt`, CUDA libraries with a
  card, the model copied from this server via `/api/v1/node/models`). CUDA is
  used when it works and set aside for a week when it fails; the Windows
  installer stays on its bundled processor engine.

### The agents

- **Fetch Agent** (cheap tier with smart review, one session per job): owns a
  job until the library provably matches the spec. The scout (`scout.py`)
  runs the usual searches, reads names, peeks inside packs for the wanted
  files and ranks a short list; the cheap model proposes one row and the
  smart model reviews that compact decision (`acquisition_review.py`) before
  anything downloads, unless code finds nothing in doubt (exact match, wanted
  files in the real listing, attributes known; skips are ledger rows). Episode
  numbering disputes are settled from TMDB episode titles in pack listings, and
  a veto only over unverified quality/audio downloads the copy once for the
  Media Agent to check. A release must open with the show's title followed
  only by numbering/year/season/quality tags; searches queue for the shared
  indexer allowance (no model turns) and repeats come from a cache. A TV
  transfer downloads only the wanted episodes and their subtitle files, by
  name once the torrent's list is known. Hard searches escalate the session
  to the smart model with the raw search tools, in waves with a small allowance
  each: a new wave needs a genuinely new candidate or a recorded identity
  conflict, and a request's repeated searches come from the cache.
  The Fetch prompt carries the request's resolved settings (the job's
  preference contract, `prompts.request_settings`; the legacy app config only
  for a job made without one) and the standards for choosing between good
  copies (`prompts.CHOOSING`, said the same in the pick review): Sparrow plays
  every soundtrack as levelled stereo, so Atmos, TrueHD, DTS and 7.1 add
  nothing; HEVC/x265 and AV1 play fine; with prefer_smaller_files the
  smallest healthy copy in the quality window, a much bigger one needing a
  real reason; a plain sense of size by runtime. The agent decides. Handles
  stalls (removing a transfer deletes its unfinished files) and reconciles
  inventory. A copy left by an ended request is taken over by a new request
  for it (resuming what was fetched) and checked by a Media session of its own;
  a live request's copy is never shared.
  An ended request's leftover transfers are cleared a day after it ends, once
  not seeding (`transfer_control.release_finished`); library files are never touched. Woken by events; hibernates between.
- **Media Agent** (cheap tier, self-escalates, one session per landed
  download): probes every file with ffprobe, matches durations against TMDB
  runtimes, detects samples/fakes, names and places files, updates
  inventory, and **reports back to the Fetch Agent** — that closed loop is
  what makes "done means spec met" real.
- **Recommender** (smart tier at low effort, one closed session per set):
  reads the person's taste (moods, limits, their own words) and the scored
  shortlist, names titles it knows once (recall: the catalogue checks them),
  explores the catalogue at most twice, makes up to five rows from
  descriptions (three catalogue searches at most; three that come up short
  end it), and saves a set of about twelve with reasons, the shelves under
  it, next interests and rows for the shelves they typed: about 6¢ a set.
  What code can put right isn't refused (each refusal is another call): a
  long reason is cut at a clause, a shelf left too short is dropped and one
  that broadens added, and picks over a limit (a director, ones they've
  probably seen, with little to go on half in one genre or three quarters
  of one kind, more adult ratings or English than their habits) give way to
  the scored set's next best, too few shelves are topped up from the code's
  own choice, and a page without a row named for their taste gets the
  closest one. Sessions never wake themselves; the
  allowance is per person per day ($0.50 ceiling). The benchmark that chose the smart model is
  `docs/agentic-audit/RECOMMENDATIONS_2026-11-29.md`.
- **Taste guide** (smart tier at low effort, one session per conversation,
  woken once per reply): reads their taste, finds titles (named from what it
  knows and checked against the catalogue, or a description searched there;
  three looks a reply), and ends each reply with ask (two to six titles it
  found, or two to four choices) or propose (changes they save). Usually two
  rounds of titles, then a proposal; about 1-2¢ a conversation, within the
  household's For you allowance and $0.25 per person per day. Nothing changes
  until they save; nothing downloads.
- **Cataloguer** (cheap tier, structured calls, no session): scores twenty
  titles per call on the profile dials and tags; about 9¢ per thousand titles,
  each title once for the household, within $0.30 a day for the server.
- **Librarian** (cheap tier, personal subscription sessions): reasons over eligible
  aired episodes, gaps and explicitly authorized upgrades. Unchanged idle facts
  cause no model calls; unfinished reviews retain their session and retry timer.
  Tools enforce the current subscription revision and shared standing allowance.

## Key API surfaces

- `GET /api/resolve?q=` — direct TMDB lookup → annotated poster cards (no
  model call; the product's search box uses `/api/v1/suggest` and Discovery).
- `GET /api/v1/suggest?q=[&wide=1]` — `titles`, `sections` (`key`, `name`,
  `label`, `total`, `titles`), `titles_at` (where the titles go among the
  sections) and `more`; `GET /api/v1/suggest/section?key=&sort=` (a section in
  full, with `personal` when it can be ordered for the viewer).
- `POST /api/jobs`, `GET /api/jobs[/{id}]`, nudge/pause/resume/cancel.
- `GET /api/v1/recommendations` (picks, shelves with their theme page, context,
  rate: titles watched lately without a verdict, persona, tone, note, prompts,
  settings, state, limited), `PUT …/settings` (`cadence` daily|3days|weekly|fortnightly|manual|off, `kinds`
  both|movie|tv, `together` household ids), `POST …/refresh`, `POST …/feedback`
  (`dismiss` | `seen` | `liked` | `disliked` | `want` | `watching` | `dropped` |
  `clear` | `remove`, with `reason` slow |
  dark | violent | scary | silly), `GET …/verdict/{kind}/{id}`, `PUT …/taste`
  (`note`, `more`, `out`, `moods`, and shelves to `add` or `remove`, in one
  save with one new set), `GET|POST|DELETE …/guide` (the Taste guide: the
  conversation, a reply as `text`, `picked` titles or `none`, start over) and
  `POST …/guide/save` (`keep`: the proposal's changes to save), `POST …/prompts` and `DELETE …/prompts/{id}` (typed
  shelves), `GET …/people`, `GET …/theme/{id}`, `POST …/events` (rows seen and
  opened), `GET …/list` (their list: titles with status, rating and where each
  stands; counts) and `POST …/import` (`text`, `filename`, `verdict` for
  pasted lines), `GET …/here` (For you from what's stored, for people who can
  only watch); the page's `setup` says whether the catalogue and the model
  are connected.
- `GET|POST /api/v1/asks`, `POST …/cancel`, `POST …/decline` (Not now, people
  who can request) — asks from people who can only watch; `GET /api/v1/shelf`.
- `GET /api/v1/admin/family` (people who see only allowed titles, their
  allowed titles and open asks, and the stored titles), `PUT
  /api/v1/admin/family/{user_id}` (`add`, `remove` title keys), `GET|PUT
  /api/v1/admin/access` (one title's `key`: who of them may watch it).
- `GET /api/journal`, `GET /api/agent-sessions` — the ops console.
- WebSocket `/ws` events: `journal`, `job_added`, `job_update`,
  `session_update` (plus legacy events).

## Rules

- **Watching is the product; the journal explains the work.** Prioritise
  playback, exact user intent and actionable state. Agents narrate progress in
  plain language. Never let hashes, seeder counts, codecs or release names reach
  a primary surface.
- **Verify reality; never trust names.** TMDB, torrent file listings, and
  ffprobe are the only ground truth.
- **Guardrails live in the tool layer**, not in agent judgment.
- **Resolve preferences centrally.** Admin defaults, personal overrides and
  explicit request choices form a versioned effective contract, within admin
  policy. Pass relevant values to agents and use the same contract in UI/tools.
- Current model defaults: Fetch cheap with smart review and escalation
  (`SPARROW_FETCH_SCOUT=off` keeps it smart throughout), Media cheap with self-escalation,
  Librarian and Discovery cheap with bounded turns and spend, the Recommender
  smart at low effort (better picks, fewer wrong ones, about 10¢ a set with shelves, rows and next interests). Cheap is
  `glm-5.3-flash`, smart is `glm-5.3` (Z.ai key in Settings → Connections or
  `ZAI_API_KEY`). The subtitle agent (household switch) is managed by `glm-5.3`
  at high effort. Cheap page checkers (`glm-5.3-flash`, `glm-5.3` second opinion
  when borderline) read every page; the manager reads only what they flag plus
  audit pages. Sources are tried in order:
  the release's text tracks, its picture (Blu-ray/DVD) tracks read by the cheap
  vision model (only with the switch on, within the title's allowance), an
  archive track for the same episode, then writing. A
  human-made track is verified, never edited (only OCR and timing fixes): a
  failing one is set aside for the next source. Ads and release credits
  ("www.…", "Subtitles by …") are the one exception: code shortlists them,
  the cheap model confirms, and those whole captions are deleted
  (`subtitle_promos.py`). Sparrow-written tracks are
  edited through tools that re-measure every change. Checker and manager spend
  share one per-title allowance (the household per-case limit unless
  `SPARROW_SUBTITLE_BUDGET` is set); the design target is under $1 per title.
  Configure with `SPARROW_SUBTITLE_MODEL`, `SPARROW_SUBTITLE_EFFORT`,
  `SPARROW_SUBTITLE_CONTRACTOR`, `SPARROW_SUBTITLE_VERIFIER` and
  `SPARROW_SUBTITLE_BUDGET`. Routine subtitle processing,
  including timing measurement and correction for foreign dialogue, is built in
  and makes no model call; no setup-agent implementation is planned now.
  Keep model roles configurable with `SPARROW_SMART_MODEL` / `SPARROW_CHEAP_MODEL`.
  GLM's own default effort is max, so every call sends one (low, high or max).
  The benchmark against the previous setup is
  `docs/agentic-audit/GLM_BENCHMARK_2026-11-25.md`.
  These defaults are the role profiles in `profiles.py`; sessions and ledger
  rows record the profile id and version they ran under. `SPARROW_PROFILES` (JSON per
  role) overrides fields for evaluations. Escalated Fetch searching gets $0.02
  of smart-model calls per wave, up to three waves; two note-only turns make
  later timer wakes back off. Spend counts per request or subscription across
  every session and profile, so neither a new profile nor a new session resets
  an allowance.
- Agent-managed downloads carry `metadata.agent_managed` — the legacy download
  poller and its metadata enrichment must skip them (the Media Agent owns landing).

## Legacy (retired; history still loads)

- The deterministic curator, coverage planner, v2 request planner, release
  decision engine, old search/suggestion routes, auto-organiser, filename
  rescan and every one-shot model call they made have been deleted, as have the
  executable CWM and the old frontend. `SPARROW_LEGACY_CURATOR` no longer
  exists. Saved CWM logs, requests/goals and activity still migrate and load;
  installed data is preserved. Learning lives in scoped agent memory notes.
- `release_parser.parse_release_name` survives only as a regex first guess for
  the scout, the import preview and the advisory `triage_parse` tool — its
  output is never final. `services/apibay.py` is the index query the Fetch
  tools use.
- Remaining non-`/api/v1` administrator routes in `backend/main.py` (config,
  health, downloads, library, metadata, logs, activity and the v3 jobs/journal
  console) have no product caller; the legacy download poller still tracks
  manually added, non-agent transfers. Retire them with their owning migration;
  `docs/agentic-audit/IMPLEMENTATION.md` records each disposition.

## Run

- Dev: `./dev.sh` (backend :8888 + vite :3000)
- Prod: `./start.sh` (builds frontend, serves from backend)
- Env: `ZAI_API_KEY`, `TMDB_API_KEY` (or set both in Settings).

## Installation handoff

When installing Sparrow for its owner, finish by returning the working browser
address, the one-time setup code and a link that fills that code automatically.
The owner creates their own administrator account and password. This is the
first-account setup step; do not describe a separate "claim" or activation process.

After the server is healthy, retrieve the handoff with:

```sh
docker compose exec -T sparrow python -m backend.agents.setup_info --url http://localhost:8888
```

Use the address the owner will actually open. `localhost` is correct for a local
installation or the owner's SSH tunnel; use the server's reachable LAN address
for a LAN installation. Do not present server-local connectivity as proof that
the owner's device can connect. For a source installation, use
`.venv/bin/python -m backend.agents.setup_info --url <browser-address>`.
Startup logs also show the code until setup is complete. The command reads the
existing code and does not create an account or rotate it. Return this handoff
privately to the owner; household invitations are generated separately in People.

## Implementation evidence

Every model and tool call is recorded in the cost ledger
([issue #15](https://github.com/sf-chris/sparrow/issues/15)):
`python -m backend.agents.ledger report|timelines|export|audit|backfill|tag --data <state dir> [--batch NAME]`
gives cost per title by phase, escalations, searches, each pick's review and what
came of it, and waste flags. Administrators read the same at `GET /api/ledger` (and
`/api/ledger/export`); Settings › Logs lists any title or recent run that is
over its target (search median ≤ 2¢, p90 ≤ 10¢, escalation ≤ 15%; subtitles < $1).
Judge acquisition and subtitle changes by a before/after ledger report on the same
titles: `tests/evals/search_bench.py` replays fixed title sets offline and runs the
live search-only benchmark (see `tests/evals/README.md`).

[The implementation ledger](docs/agentic-audit/IMPLEMENTATION.md) records current
cleanup dispositions, recovery guarantees, evaluations and outstanding work.
The initial 30-case controlled contract suite is reproducible with
`tests/evals/run_contracts.py`; paid model selection and device acceptance remain
separate gates. New tool invocations must be recorded before effects and results
before notifications; never replay uncertain effects without inspecting receipts.
Large results must use the [evidence archive](docs/agentic-audit/EVIDENCE.md), with
explicit partial previews and retrieval references. Do not silently cap observed
inventories or treat a preview as proof that an item is missing.

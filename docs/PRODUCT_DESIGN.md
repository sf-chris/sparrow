# Product design contract

Sparrow looks and behaves like the household's own weekly TV guide: what you
have is listed, what you want is circled, and what is coming is billed. It
replaces the earlier pastel "happy little home" design (and the rejected dark
cinematic direction). The owner chose this direction on 28 September 2026 from
an [impeccable](https://github.com/pbakaus/impeccable) direction round, with
structural UX change approved. [IMPLEMENTATION.md](IMPLEMENTATION.md) records
the implemented scope.

The use scene decides the details: evenings, on a phone on the couch and on a
TV-connected computer across the room. Type is large and condensed, focus is
visible at distance, and every list works with arrow keys.

## Print, pen and highlighter

| Role | Value | Use |
| --- | --- | --- |
| Newsprint | `#eae9e5` | Page |
| Lifted paper | `#f6f5f2` | Inputs, coupons, sheet footers |
| Print black | `#181410` | Text, rules, reversed bars, primary buttons |
| Secondary ink | `#433f3a` | Supporting text |
| Channel teal | `#156068` | Sparrow's band: masthead, day band, cover and sign-in |
| On teal | `#f3f2ec` | Type and rules on the band |
| Marigold | `#f1c45e` | Small doses only: the current choice on black, play buttons, progress on artwork, focus on teal |
| Biro blue | `#0a4ac5` | The household's hand: links, focus, request circles, ticks |
| Red | `#b70012` | Problems only |
| Screen | `#0b0a08` | The player |

Large fields are the mid-dark teal, never a bright colour, so the guide stays
comfortable in a dark room (the first bright-yellow version was too glaring).
Marigold never covers an area larger than a button and never carries text
meaning on newsprint. Selected tabs and segments are black with marigold text;
the selected masthead link is a newsprint pill. Focus rings are biro blue on
paper and marigold on teal.
All text pairs meet WCAG AA; the tokens live in `frontend/src/product/product.css`.

**Type.** Archivo is the single, locally bundled variable family (weight
100–900, width 62–125%), a Franklin-Gothic-style grotesk. Display uses width
62–68% at weight 900 in capitals; listing titles use 76–82% at weight 750–850;
bar labels use 112–115% capitals; body text is 100%. Numbers are tabular.
The root size grows from 16px on phones and laptops to about 18px at 1920px
and 22px at 2560px, so a TV across the room gets a proportionally larger guide.

**Grammar.** Reversed black bars name listing sections. Dotted leaders join a
title to its facts. A left column carries time: real event times in Logs, and
honest age since the last update (“now”, “12m”, “2h”) for requests, never an
invented broadcast time. A–Z index letters hang in the gutter. Flags are small boxed capitals, used only for exceptions (offline,
needs subtitles, checking, paused, stuck); a playable title carries no label.
Every input, select and segmented choice is a square coupon field; only
buttons and tabs are pills. The request form is a dashed coupon with a
scissors mark. The biro circle draws once around wanted titles (Coming up and
open requests) and nowhere else; a biro tick marks watched, saved and already
in your collection. The loading state is the sparrow doodle drawing itself.

## Voice

Sparrow reads like a listings page, not an assistant: short, factual, British
English. Apple TV, BBC iPlayer and printed TV guides are the reference.

- Sections are nouns (Tonight, Coming up, Collection, Following). Buttons say
  what happens (Play, Resume S1 E3, Request, Follow this series, Look again).
- No lede under a page title. Keep one only when it changes what someone will
  do, as on Defaults and Preferences.
- Hints state consequences people can't see: cost, sign-outs, expiry, what is
  left unchanged. Never reassurance, and never an explanation of the product.
- State, not narration: “Starting…”, “Paused”, “Stuck”. Sparrow never speaks
  in the first person.
- Errors say what happened and what to do, in two short sentences at most:
  “This copy won't play. Try another format under Playback help.” No “please”
  and no apologies.
- No rhetorical rhythm: no lists of three for effect, no paired fragments, no
  semicolons, no em dashes.
- The household's words: film, series, season, episode, collection, storage,
  computer, download app. Not media, content, assets, transfers, staging or reasoning.
- Digits for numbers: “7 days”, “24 min left”, “S1 E3”, “Airs 5 Oct”.

Request flags are Stuck (needs a retry), Stopped (cancelled or given up),
Failed and Arrived. Title flags are Offline, Needs subtitles and Checking.

## Structure

There is one page, **Home**, with search and a **Library** link in the top
bar, plus the account initial for settings (Your list and Library are there
too). Phones use a three-item tab bar (Home, Library, You) and keep the
search box under the day. There is no requests
page: open requests live under Home's Requested, and each opens its own page.
`Ctrl/Cmd+K` goes to Home's search; `/` focuses the page's search field; arrow
keys move between titles, rows and covers anywhere they are listed.

- **Cover (public):** a teal magazine cover. Giant logotype, one line
  (“Say what you want to watch.”), one action (Sign in, or Set up Sparrow on a
  new server) and a labelled example listing showing a request, an arrival and
  a resume. Sign-in, setup and invitations are coupons on the same cover.
- **Home (`/`):** the person's own page. The day name, set huge in the teal
  band that continues from the masthead, is the heading and the only
  display-size title in the app besides a title's own name. Beside it:
  **Tonight** shows the two things they watched most recently in the last two
  weeks (a still, time left, a direct play button); older ones quietly leave
  it, and its See all opens Library › Not finished. **Requested** lists their
  own asks and requests (Waiting for OK, On its way, Paused, and Ready for
  three days once here); administrators also see **Asked for**: what people
  who can only watch asked for, with Request and Not now. The main column is
  **Collection** (their To watch titles not requested, here first; See all
  opens Your list) and **New for you** (For you's picks and shelves, leaving
  out anything here); people who can only watch get **For you** instead:
  what's here that suits them, with a reason. Cards with a state under them
  keep it, and any menu, level across a row. On Your list each cover has a
  menu for where they are with it (To watch, Watching, Watched, Dropped, Not
  for me) and, apart from it, thumbs for Loved and Didn't like. Typing in the search box turns the page into
  results, typos and all, from the first letter: **In the collection** first,
  then **Not here yet** (Save, or Ask for people who can only watch), then
  sections for people, studios and genres. The rest of the best match's name
  follows the typing, faded; Tab or → takes it. Text that names no title gets
  one line (“No film or series called …”) and is never sent to an agent. The
  search persists in the URL; `/discover` and `/search` open Home with it.
- **Library (`/library`):** the household's collection: an A–Z listing with
  cover thumbnails, or a covers view. Search, type, sort, availability (with
  Not finished: what they started and didn't finish, the last one first) and
  view persist in the URL.
- **Title:** a feature spread. Big condensed title, facts line, synopsis, one
  primary action (Play or Resume with the episode) and Request. Open requests
  show as a circled “Coming up”. Following is a single line with Edit and
  Check now. Episodes and copies are listed below with progress and ticks.
- **A request (`/request/:id`):** one request's scope, the agent's latest
  note, recovery actions (Pause, Resume, Try again, Cancel), what Sparrow
  picked and its notes. Opened from Coming up, a title's “Details” and Logs.
- **Player:** the black TV screen with Sparrow's own controls: a large marigold
  play button, back 10s and forward 30s, a marigold scrubber, tabular times, mute
  and full screen (Space/K, ←/→, M, F). When a TV is in reach, a named Play on
  TV pill sits top right. Audio and subtitle choices sit under the
  video; Playback help and Subtitle help are disclosures. Subtitle help offers
  Get subtitles, optional Check subtitle sync, and Fix subtitle timing. Each
  title/episode also opens those controls. Available tracks are distinguished
  from sync-checked tracks; paid checking is optional in shared preferences.
- **Settings:** a left index grouped You (Preferences, Following, Account, Logs),
  Household (People, Defaults) and Server (Computers, Connections, Sparrow
  Connect, Setup), with Sign out beneath. On phones the index becomes a
  scrolling strip with Sign out beside it. People is a cast list; Computers
  lists every computer, this server first (marked Runs Sparrow), each with one
  card design: its disks drawn as bars (Sparrow in teal, other files hatched,
  free as paper) with "Nearly full" flagged, then a dotted line per job
  (Storage, Playback, Downloads, Subtitles) ending in a biro tick and Ready,
  a quiet Off, or the problem in red with a Fix pill, then a Version line
  (date · commit) ending in Up to date, Latest is … with an Update pill in
  print black, Updating…, or Update didn't work with Try again. A folder's path
  on its line is underlined and chooses another folder: a one-folder chooser
  that opens beside the folder in use with it selected, selects on click, opens
  a folder with its arrow, and names the result on its one button ("Keep titles
  in Films"). A library holding titles then asks whether they move (shown on the
  card as "Moving from" with a count) or both folders stay. A Found line under
  Storage says when Sparrow last looked in its folders and ends in a round
  refresh button that looks again (it turns while looking). Before it sits a
  tick and "Added 23", or "3 need a name" with a Review pill (print black: a
  question, not a problem). Nothing new says nothing. Review lists each file
  with Sparrow's reason, "Which title is this?" and Not a title. Change jobs is a
  checklist with a consequence under each job; Add a computer pairs, asks what
  it does, then asks only for the folders those jobs need; Set up again shows
  the same command, which repairs without touching folders or jobs. Sparrow
  Connect is one device card in the Computers grammar (Address and Port lines
  with ticks), its only page action Turn on. Add a phone (Account ›
  Devices) shows the code beside three numbered steps and confirms by itself
  when the phone signs in. The same code is Open on phone: a round phone beside
  the account's initial in the masthead (not on phones), named on hover, that
  opens the same dialog; the phone opens on the page it was shown from. Logs is a
  timed listing (time, title, summary, action) whose filters persist through
  pagination and reload; administrators see titles over their cost target
  above it. Following lists every title you follow with its controls (not
  shown to viewers). Preferences label only personal or server-limited values.
- **Setup:** numbered steps with the current step circled; two start choices;
  a check list with ticks for what is ready.
- **Dialogs:** paper sheets headed by a black bar; bottom sheets on phones.
  Focus containment, Escape and focus restoration are required.

## Themes

The Guide is Sparrow's official theme. Each person can choose another under
You → Preferences → Theme; it applies at once, is stored with their account
(outside the preference contract agents use) and is painted before the app
loads on the device's next visit. Themes change colour, type, shape and
density. They never change structure, words or behaviour.

| Theme | For | Character |
| --- | --- | --- |
| Guide | Everyone (default) | Newsprint listings, teal band, condensed capitals |
| Cinema | Film nights, the TV across the room | Dark streaming shelves, Manrope, rounded art, no rules |
| Clear | Older eyes, low vision | Large print: Atkinson Hyperlegible Next, warm paper, no dark fields, one blue, amber focus halo |
| Saturday | Kids | Fredoka, round blue shelves, sunshine buttons that press down, tilted posters |

Cinema is the only dark theme. Clear and Saturday each use one colour and one
highlight; their character comes from type size and shape, not more colours.

Every theme passes the same axe and overflow checks as the Guide
(`tests/browser/themes.cjs`). Red stays reserved for problems and the player
stays dark in all of them. A theme restates the palette and faces in
`frontend/src/product/themes.css`.

## Product and verification boundaries

Use actual collection and account facts. Never invent availability, progress,
recommendations, household permissions or request authority for presentation.
Existing copies, preference inheritance, scope, acquisition limits, media
verification and backend permissions remain authoritative. Example content on
the public cover is labelled as an example.

Inspect real browser renders at 360, 390, 768 and 1440px, and at 1920px for
TV use, including errors, empty collections, unavailable artwork and dialogs.
`tests/browser/ci.sh` runs the journeys with axe checks; `tests/browser/gallery.cjs`
photographs every screen from a fresh fixture for design review. Fictional
geometric fixture covers are test data, not real titles or recommendations.

## Artwork and font provenance

The sparrow doodle, pen circle and tick are original SVG in
`frontend/src/product/Brand.tsx`; `frontend/public/icon.svg` repeats the
doodle on teal. Archivo (Omnibus-Type) is bundled locally under the SIL OFL
with its notice in `frontend/public/assets/font-licenses/`. The themes add
Manrope, Atkinson Hyperlegible Next and Fredoka, each a Latin subset bundled
locally under the SIL OFL with its notice in the same folder; a font downloads
only when someone uses its theme. DM Sans, the pastel illustrations and
Tailwind have been removed.

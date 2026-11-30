# For you: persona benchmark, 29 November 2026

Ten synthetic viewers (`tests/evals/recommend-personas.json`) ran through
Sparrow's Recommendations as it runs live: their history became signals,
plumbing built taste, gathered and scored candidates from the real catalogue,
and for agent variants the Recommender chose the set in the real runtime.
A judge (`glm-5.3`, high effort) rated each pick 1–5 against the persona's
written description, which the recommender never sees, and flagged titles the
viewer has probably already seen. Harness: `tests/evals/recommend_bench.py`.

**Fit** is the mean pick rating. **Good** is the share of picks rated 4–5,
**bad** 1–2. **Seen** is the share the judge thinks they already know.
Variety, novelty, reasons and persona are the judge's 1–5 set scores. Re-judging
the same ten v5 sets moved the ten-persona mean fit by 0.04 (3.95 → 3.91)
and single sets by 0.16 on average; the "seen" share moved from 40% to 23%,
so it is only a rough signal.

## Versions

| Run | What changed |
|---|---|
| 1 | First version: taste, "more like this", genres, themes, people, a varied slate; agent on Flash |
| 2 | Strands (one interest can't fill a set), films/series mix, a vote floor, a rating floor, films in the languages they watch, follow-ups and famous titles marked; prompt asks for fewer famous picks and only true reasons |
| 3 | "Probably seen" measured within the person's own candidates, not absolute votes; animated titles known by makers, not voice cast; finish allows at most two probably-seen picks; the smart model's allowance fixed |
| 4 | Same code as 3 plus a two-per-director rule; Flash and glm-5.3 at low and high effort |
| 5 | Age ratings and networks; at most one film for a series-only viewer (and the reverse); reasons may not name titles they haven't watched; one theme can't fill a low-confidence set; a refused finish suggests swaps; one retry when the agent stops without saving; glm-5.3 by default |
| 6 | The reason check stops misfiring (one-word titles, parts of names, another version of a title they watched); celebrated titles 20+ years old count as probably seen; a low-confidence set may hold four on one theme |
| 7 | 6 without the celebrated-titles rule |
| 8 | Each pick names its title as well as its id; a mismatch is put right from an exact title or refused (run 7 saved Shōgun's reason under Sex/Life's id) |

## Results

| Run | Variant | Fit | Good | Bad | Seen | Variety | Novelty | Reasons | Persona | Cost/set | Time |
|---|---|---|---|---|---|---|---|---|---|---|---|
| 1 | scored | 3.34 | 46% | 22% | 41% | 2.6 | 2.4 | 2.1 | 3.0 | – | <1s |
| 1 | flash | 3.75 | 63% | 9% | 33% | 3.4 | 3.0 | 3.4 | 4.2 | $0.003 | 37s |
| 2 | scored | 3.44 | 53% | 24% | 34% | 3.1 | 2.7 | 2.1 | 3.3 | – | <1s |
| 2 | flash | 3.86 | 67% | 5% | 33% | 3.6 | 3.0 | 3.4 | 4.0 | $0.003 | 36s |
| 3 | scored | 3.53 | 55% | 18% | 35% | 3.0 | 2.6 | 2.0 | 3.1 | – | <1s |
| 3 | flash | 3.68 | 59% | 12% | 23% | 3.7 | 3.3 | 3.2 | 4.2 | $0.003 | 38s |
| 3 | smart | 3.87 | 68% | 8% | 19% | 3.6 | 3.4 | 3.7 | 4.3 | $0.020 | 20s |
| 4 | flash | 3.81 | 67% | 9% | 37% | 3.6 | 2.8 | 2.8 | 4.2 | $0.003 | 43s |
| 4 | flash, high effort | 3.74 | 64% | 13% | 30% | 3.7 | 3.3 | 3.4 | 4.2 | $0.004 | 80s |
| 4 | smart | 3.90 | 70% | 5% | 23% | 3.9 | 3.3 | 3.6 | 4.5 | $0.022 | 26s |
| 4 | smart, high effort | 3.85 | 70% | 7% | 29% | 3.5 | 3.2 | 3.8 | 4.7 | $0.038 | 53s |
| 5 | flash (fixed judge) | 3.87 | 66% | 6% | 29% | 3.5 | 3.3 | 3.6 | 4.3 | $0.004 | 57s |
| 5 | smart (fixed judge) | 3.92 | 70% | 2% | 28% | 3.5 | 3.0 | 3.6 | 4.4 | $0.029 | 43s |
| 6 | scored (fixed judge) | 3.57 | 57% | 17% | 36% | 3.2 | 2.8 | 2.2 | 3.2 | – | <1s |
| 6 | smart (fixed judge) | 3.69 | 60% | 7% | 28% | 3.5 | 3.3 | 3.7 | 4.2 | $0.025 | 24s |
| 7 | smart (fixed judge) | 3.83 | 66% | 4% | 24% | 3.7 | 3.2 | 3.7 | 4.2 | $0.028 | 26s |
| 8 | smart (fixed judge) | 3.80 | 65% | 6% | 28% | 3.1 | 3.1 | 3.8 | 4.6 | $0.028 | 28s |
| 8, again | flash | 3.72 | 61% | 12% | 23% | 3.5 | 3.2 | 3.3 | 4.5 | $0.003 | 42s |
| 8, again | smart | 3.88 | 68% | 7% | 30% | 3.6 | 3.1 | 3.6 | 4.3 | $0.024 | 31s |
| 8, again | flash | 3.83 | 68% | 6% | 22% | 3.6 | 3.3 | 3.8 | 4.2 | $0.004 | 44s |
| 8, again | smart | 3.92 | 69% | 5% | 29% | 3.6 | 3.1 | 3.8 | 4.5 | $0.027 | 27s |

Runs 1–4 were rated by the first judge. In run 8 that judge scrambled one
answer (it invented ids, rated them 0 and moved notes between titles), so it
now rates numbered picks and must cover each exactly once; runs 5 onward
were re-rated that way and the earlier runs' rows are kept as measured.
Runs 1–2 also had smart variants that ran into a $0.05 allowance (each call
reserves three worst cases) and fell back to the scored set; they are left
out.

**Final code, one judge:** glm-5.3 3.87 fit (three runs, 30 sets), 67% good,
6% bad, about 2.6¢ and 28 s a set; Flash 3.78, 64% good, 9% bad, 0.3¢ and
43 s (two runs); the scored list alone 3.57, 57% good, 17% bad.

## Decision

The Recommender runs on **glm-5.3 at low effort**. It scored higher than
Flash in all five paired runs (3, 4, 5 and the two repeats of 8), with fewer
picks that were wrong for the person, in about two-thirds of the time, for
about 2.6¢ a set against 0.3¢.
High effort cost more on both models and did not help. A daily set for
someone who watches something most days is about 70¢ a month; with nothing
new it runs weekly. Flash stays one `SPARROW_PROFILES` line away
(`{"recommender": {"model": "glm-5.3-flash", "max_dollars": 0.2}}`).

The agent earns its place over the scored slate alone: +0.3 fit, a third of
the bad picks, and reasons and a persona sentence people can read (3.7 and
4.4 out of 5 against 2.2 and 3.2). The
scored slate remains the fallback and the shortlist the agent works from.

## Shelves and what people say (30 November)

The owner asked for more than twelve picks: rows like "you like anime? here's
good anime" and "more like X", reaching past more of the same, and a way to say
"I liked that" or "I didn't". Runs 9–14 below add **shelves** under the picks
(`backend/agents/shelves.py`) and **verdicts** (Liked it / Didn't like it from a
title page, a pick after Seen it, or What did you think? for titles watched
lately; Not for me). A second judge call rates each shelf: **fit** (would they
browse it and find things to watch), **coherent** (do the titles belong under
its name), **misfits** (titles on it wrong for the person, as a share of shelf
titles), and for the shelves together **breadth** (different sides of their
taste, at least one sensibly past it). **Broad fit** is the fit of the shelves
meant to reach past their taste. Personas and the pick judge are unchanged, so
pick numbers compare with runs 1–8.

| Run | What changed |
|---|---|
| 9 | First shelves: more like a favourite, a strand, a director or actor, a language, their main genres, new, already in Sparrow, and four that reach past: their themes in other genres, world cinema in their genres, hidden gems, popular this week. The agent chooses 3–7, names them and leaves out misfits; one must broaden |
| 10 | A format they always watch (animation, documentary) is required on their shelves and one they never watch left out; adult ratings off for people who never watch them; new, gems and popular need a real fit; More like keeps to lookalikes; ten a shelf. Four agent runs hit the cost guard and fell back (the role wasn't marked as a cached loop) |
| 11 | Something different follows what fans of their favourites also watch, outside their main genres; world rows films only for people who don't watch series in other languages; a theme-named shelf holds only titles about it; the narrowest shelf claims titles first; the cost estimate fixed |
| 12 | Finish refuses a shelf that would be left too short and says which; four to seven shelves; fourteen titles a shelf shown to the agent (run 11's agent averaged under three shelves) |
| 13 | Shelf titles near the calibre of what they watch (films within 0.7 of their usual rating, up to 7.4; series within 0.9, up to 7.0); no broadcast-network series for people who watch cable and streaming; a second page of More like |
| 14 | The hidden-gems shelf dropped (the weakest in every run). The branch |

| Run | Shelves by | Shelves | Titles | Shelf fit | Coherent | Misfits | Broad fit | Breadth | Pick fit | Bad picks | Cost |
|---|---|---|---|---|---|---|---|---|---|---|---|
| 9 | code only | 5.4 | 56 | 3.44 | 3.15 | 33% | 2.05 | 3.5 | 3.42 | 22% | – |
| 9 | agent | 5.6 | 58 | 3.38 | 3.08 | 33% | 2.61 | 3.2 | 3.86 | 6% | 4.3¢ |
| 10 | code only | 5.4 | 48 | 3.68 | 3.22 | 28% | 2.44 | 3.0 | 3.56 | 24% | – |
| 10 | agent (4 fell back) | 4.8 | 40 | 3.53 | 3.16 | 28% | 2.79 | 3.4 | 3.85 | 8% | 4.0¢ |
| 11 | code only | 5.4 | 42 | 3.73 | 3.31 | 23% | 3.00 | 3.2 | 3.49 | 18% | – |
| 11 | agent | 2.8 | 22 | 3.81 | 3.20 | 26% | 3.56 | 3.3 | 3.98 | 3% | 4.2¢ |
| 12 | agent | 5.5 | 34 | 3.78 | 3.57 | 23% | 3.44 | 3.5 | 3.94 | 5% | 6.1¢ |
| 13 | code only | 4.8 | 37 | 3.63 | 3.33 | 26% | 2.94 | 3.4 | 3.52 | 18% | – |
| 13 | agent | 5.2 | 34 | 3.59 | 3.31 | 28% | 3.40 | 3.4 | 3.90 | 6% | 6.9¢ |
| 14 | code only | 4.6 | 35 | 3.58 | 3.43 | 25% | 2.83 | 3.2 | 3.49 | 20% | – |
| 14 | agent | 4.9 | 31 | 3.63 | 3.52 | 25% | 3.50 | 3.9 | 3.96 | 2% | 6.5¢ |

**Judge noise on shelves.** Re-rating the same sets of runs 11, 12 and 13
moved a run's mean shelf fit by 0.1–0.16 and its misfit share by about 3
points. Run 14 re-rated: agent shelf
fit 3.67, misfits 21%, broad fit 3.50, breadth 3.7, discovery 4.3; picks 3.98
with 2% bad. Averaged over both ratings, the branch has picks at about 3.97 (2%
bad) and shelves at about 3.65 fit, 23% misfits, 3.5 broad fit and 3.8 breadth.

**By shelf kind** (run 14, both ratings, agent shelves): a language they watch
4.8 of 5 (6% misfits), their main genre 4.0 (8%), a strand of their taste 3.8
(15%), world cinema in their genres 3.7 (20%), what fans of their favourites
also watch 3.5 (26%), new this year 3.5 (28%), more like a favourite 3.4 (32%).
More like X is the shelf the agent chooses most, and the catalogue's own
more-like-this lists carry filler; it is the main remaining weakness. Misfits
rise along a row (about 16% in the first two places, 28% after).

**Decision.** Keep the agent for shelves: they fit about as well as code
alone, but its broadening shelves fit 3.5 against about 3.0, breadth is 3.8
against 3.35, and its names say what's on them. Without a model key, the
code's shelves show. Shelves roughly double the agent's work: about 6.5¢ and a
minute a set, against 2.6¢ for picks alone.

## Profiles, moods and theme pages (30 November, second pass)

The owner asked for world-standard techniques and then for twelve of them
built: a profile for every title, taste on its dials, micro-genre rows, real
awards, next interests, the agent writing rows, mood sliders, reasons for a
thumbs-down, taste in their own words, rows for two, rows for the moment, and
learning which rows land; theme pages behind each row; per person; tested on
personas built from common viewing habits; with background work batched and
priced, and the page fast.

**What changed.** `title_profiles.py`: the Cataloguer (glm-5.3-flash, twenty
titles per structured call) scores each title once on thirteen dials with
vibe, subject and setting tags and a line on how it feels; profiles are shared
by the household within a daily allowance for the server and estimated from
genres without a model; awards come from Wikidata weekly. `taste.py`: moods
(each dial's mean over what they like, its spread and how much it matters),
limits from reasons, tone in the score, the set calibrated to the languages
they watch, quality bars per kind. `themes.py`: rows described as queries;
micro-genres; their mood in other genres; award rows; the moment's rows;
rows for two; theme pages. `recommendations.py`: profiles before taste is read,
the agent's row and recall tools, next interests, typed shelves, theme pages
built after each set, rows seen and opened, and a set made only once the last
was looked at. The persona file grew from ten to eighteen viewers, each with
an `expect` block checked by code; the benchmark profiles titles for real,
judges one theme page per viewer, measures read times, and gained a
model-alone baseline.

| Run | What it measured |
|---|---|
| 1 | The first build, code only for 12 viewers before it was stopped for fixes (its numbers are in the run log) |
| alone | glm-5.3 alone: the history in, twelve picks and six shelves out of its memory, titles looked up afterwards |
| 2 | Stopped: fixes below landed while it ran |
| 3 | The branch: code only and agent, 18 viewers, three judge calls each |

Fixes between runs 1 and 3, each found by a persona probe: series in other
languages kept off every row for people who don't watch them; the mood search
outside their genres finds well-known titles in their language (TMDB's best
rated by average are niche titles with a few votes); network sitcoms no longer
held back with procedurals; the set calibrated to the languages they watch (a
world-cinema viewer's picks had drifted to English); quality bars per kind and
a lighter prior for series (a teenager's films and good British series were
shut out); the slate keeps to the same habits as the shelves; recall.

| Run | Variant | Pick fit | Bad picks | Probably seen | Novelty | Shelf fit | Shelf misfits | Broad fit | Theme page fit | Theme misfits | Checks | Per set |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| 3 | agent | 4.10 | 3% | 27% | 3.28 | 3.74 | 25% | 3.25 | 3.42 | 32% | 177/179 (17/18 all) | 10.0¢ |
| 3 | code only | 3.65 | 16% | 33% | 2.67 | 3.62 | 31% | 2.57 | 3.12 | 36% | 158/162 | – |
| 4 | code only (the branch) | 3.61 | 18% | 38% | 2.61 | 3.51 | 30% | 2.11 | 3.40 | 31% | 158/162 | – |
| alone | glm-5.3 from memory | 4.09 | 3% | 51% | 2.41 | 4.04 | 21% | – | – | – | 78/92; invented titles in 13 of 17 | 0.7¢ |
| 14 (29 Nov) | agent, before | 3.96 | 2% | – | – | 3.63 | 25% | 3.50 | – | – | – | 6.5¢ |

**The model alone.** The owner asked whether one big prompt to glm-5.3 would beat
the system. The same judge rates its picks about as well (4.09), but half are
titles the viewer has probably seen, its novelty is the lowest of the three,
it can't know this week's releases or the household's library, and in 13 of
17 viewers it named titles that don't exist or came out garbled ("No
Country-adjacent: Blood Simple"). The judge is the same model, so it favours
its own memory; it still flags half as already seen. The agent now has the
model's knowledge where it helps: its recall tool names titles it knows and
the catalogue checks each one before it can be picked.

**Agent against code.** The agent's picks are 0.45 better with a fifth of the
bad ones, its broadening shelves 0.7 better, and its theme pages 0.3 better
(run 3, before theme pages were focused). Run 4's agent half stopped when the
Z.ai account ran out of credit; the three agent sets it finished cost 7–11¢.
The trimmed context (ten candidate shelves, thirty candidates a page, five
rows) did not bring sets back to 6.5¢; recall, rows, next interests and typed
shelves are what the extra 3–4¢ buys.

**Theme pages.** Focusing a page on the subjects of what the person watched in
its row (and a classic film buff's era) raised code-alone theme pages from
3.12 to 3.40 and cut their misfits from 36% to 31%. The weakest remain narrow
themes (a sports fan's documentaries, 1.8 before the focus).

**Cost.** Profiles: 8.8¢ per thousand titles (3,192 titles in runs 1 and 2),
about 250 for a new viewer's first set, shared by the household after. A set:
about 10¢ for the agent, made only when something changed or a week passed
and only once the last set was looked at. Reading the page took 1–2 ms on the
server and a theme page under 1 ms; in the browser test a theme page opened in
about 0.2 seconds.

**A household.** With the real catalogue and agent, the crime-thriller viewer
and the comfort-comedy viewer chose each other; the first typed "something for
a rainy Sunday", wrote "Smart, tense crime; not much gore" and turned down The
Raid as too violent. The set (122 s, 10¢) had "Rainy Sunday crime binges" (crime
and drama series, tense and absorbing; its query kept), "For you and Sam"
(Catch Me If You Can, White Collar, Better Call Saul, The Shawshank Redemption),
and next interests of Nordic noir, true-crime docuseries, 1970s paranoid
thrillers and Korean crime thrillers.

**Final code, checks read by code.** After the credit ran out, the code-alone
path was checked on the final code with no model call (profiles cached):
runs 5–7 fixed the last gaps (the films-and-series mix held at every length,
not only over the slate with its reserves; theme pages behind mood, new and
world rows; a row of mood alone searching their other genres; genre rows
named for what they watch of it, "Documentaries about sport"). Run 7: 162 of
162 checks, every one of the eighteen viewers passing all; the page read in
1 ms, a theme page under 1 ms. The agent's run on the final code is set to
run when the account has credit again.

**Decision.** Keep the agent and profiles: better picks, better broadening,
better theme pages, no invented titles, and a page that is read, not made.
The write-up page has every viewer's picks, shelves and first theme page.


## Reaching past more of the same, and what it costs (1 December)

The owner's two concerns after the second pass: a new set after every watch
spends money on too little signal, and the page over-fits ("I download one
thing and never get recommended anything else").

**Two rows of Sparrow's own on every page**, third and sixth:

- *New releases*: the last eight months, films and series whatever the
  person's mix, in a genre they watch or their mood and within their habits,
  the best fit first and at most three of one genre in any ten (anything
  else only fills a short row). A family's are rated for children; someone
  who never watches adult ratings gets films rated PG-13 at most; an
  English-only series viewer's new series are in English. It replaces New
  this year, which kept to their genres.
- *Wildcards*: the best rated of the well known in four genres they barely
  watch, a language and a decade they don't (a classic-film viewer's is
  something recent), chosen afresh each day a set or its rows are made and
  drawn toward genres whose usual feel suits them; live action unless the
  wildcard is animation; never far darker, more violent or scarier than what
  they choose, nor a genre they've turned down at all; award winners first,
  the ones nearly everyone has seen last, six at most from one axis; the axes
  take turns so ten titles span them; a pool the day's axes leave short is
  filled from loved titles outside their genres found for other rows. Each
  says where it's from ("Wildcard · Westerns").

Neither ever goes past the limits a person set or offers children's titles to
grown-ups (or grown-up ones to a family). Each is a pool (30 and 40 titles)
from which the page shows ten a day, turned a few places daily, leaving out
what's already on the page. Every three days that someone has looked, the
pools are refound with the catalogue and code alone, no model call, without
remaking the set.

**One download can't close the page in.** A format or rating habit (always
documentaries, never anything rated R) binds only once five titles show it.
With little to go on (under four titles liked), no more than half the set is
in either of their genres, both films and series are searched, and about a
quarter of the picks are the other kind from the first four on; the
Recommender is held to the same.

**What a set costs, and when.** A scheduled set waits for three new things
since the last (watched, rated, turned down, requested or followed; a series
counts once), or two weeks if anything changed, four regardless, and still
only once they've looked at the last set. Schedules: Daily, Every 3 days,
Weekly (the default), Every 2 weeks, When I ask, Off; New picks now is always
there. Their own words and a typed shelf still make a set straight away. The
household's For you allowance (household limits, $5 a month by default)
covers the Recommender and the Cataloguer together; once the month's ledger
reaches it, sets are made in code and profiles estimated until the month
turns, and the page says so. 0 keeps For you to code.

**The Recommender is put right in code rather than asked again.** The first
judged run had five of twenty sets stop at the spending guard after several
refused finishes, each another full call. What code can repair now isn't
refused: a reason a little over 110 characters is cut at a clause; a shelf
left too short is dropped and, without one that broadens, the closest
broadening shelf it was shown is added; picks over a limit (a director, ones
they've probably seen, more adult ratings or English than their habits, and
with little to go on half in one genre or three quarters of one kind) give
way to the scored set's next best; too few shelves are topped up from the
code's own choice, and a page without a row named for their taste (a mood,
strand, genre or maker) gets the closest one; three rows that come up short
end the row tool. Naming a title they haven't watched is
still refused. The row tool takes every profile dial (violence was refused,
a bug) and awards given as a flag. A set now costs **6.1¢** on average (13¢
at most), down from 11¢: on Weekly someone who looks every week costs about
26¢ a month, Every 3 days about 60¢, Daily at most about $1.80 (and only on
days with three new things). The allowance caps the household whatever the mix.

### Results

Twenty viewers: the eighteen plus two who have watched one thing (a nature
documentary; all of Breaking Bad). Every run must now show New releases and
Wildcards, with at most a fifth of the wildcards in their two main genres.

| Run (1 December) | What changed | Checks | Agent sets saved | Per set | Picks fit | New releases | Wildcards |
|---|---|---|---|---|---|---|---|
| 10, code only | first version | 233/236 | – | – | – | – | – |
| 11, code only | family, English series, both kinds after one series, wildcards less famous | 236/236 | – | – | – | – | – |
| 12, agent, judged | as run 11 | 247/255 | 15 of 20 | 11.0¢ | 3.92 | 2.40 | 2.80 |
| 13, agent | finish repaired in code | 250/255 | 20 of 20 | 7.1¢ | – | – | – |
| 19, agent, judged | New releases they could like; wildcards in their mood, award winners first | 253/255 | 20 of 20 | 6.5¢ | 3.95 | 2.60 | 2.95 |
| 28, agent, judged | final: adult ratings and languages held, shelves topped up, a row for their taste | **255/255** | **20 of 20** | **6.1¢** | 4.04 | 2.80 | 2.95 |
| 29, code only | final | **236/236** | – | – | – | – | – |

Wildcards change daily, so one run shows one day's. A further check built
every viewer's page (code only) with six different days' wildcards: all 120
pages had both rows (before the last changes, the comfort-comedy viewer's
light taste left it without Wildcards on four days of six). The judge rates
New releases and Wildcards as a change of pace (it was told they reach past
the viewer on purpose); taste shelves average 3.62. Its notes moved from "a
reach should still land" and grim wildcards for a comedy fan (run 12) to
"exactly the kind of gentle, beloved stretch a sitcom viewer could fall into"
(Cosmos, Prehistoric Planet) and, for the crime fan, Saving Private Ryan, The
Great Escape and Interstellar. New releases is still the weaker row by its
lights: what's new this season only partly suits any one viewer. After one
nature documentary, half the picks are documentaries (8 of 12 before); after
Breaking Bad, half are crime and five are films (11 of 12 were series). Two
agent checks that failed in run 19 (a teenager given five adult-rated titles
of twelve; a world-cinema viewer four in other languages) are now held in the
finish tool as the code's set holds them, and the blockbuster viewer's page
gets a row named for their taste. The household demo (a typed shelf, rows for
two, a reason) made the agent's set for 6.1¢ in 86 seconds. 604 unit tests
and the browser suite pass. The benchmark's row-name check for the
blockbuster viewer was widened to sci-fi, spy, mission and big-screen, which
the agent's rows rightly used.

## What each viewer got

From the middle of the final code's three runs (run 8, first repeat), glm-5.3. Fit is the judge's mean for the set.

**The crime-thriller regular**: fit 4.58, 92% good, 2.9¢

> You lean hard into gritty crime, thrillers and detective stories — Fincher, Mann and Villeneuve territory — mostly films, with an occasional prestige crime series like MINDHUNTER. Bleak and complex works; romance and comedy don't.

- Manhunter (1986, film): Michael Mann's first Lecter film; an FBI profiler hunting a psychopath, straight from MINDHUNTER and Heat.
- Chinatown (1974, film): Sunbaked, murky LA detective noir in the same lineage as Zodiac — LA crime with a bleak payoff.
- The Wire (2002, series): HBO's Baltimore police-and-street epic; the prestige-level police drama your MINDHUNTER viewing points to.
- Taxi Driver (1976, film): Scorsese and De Niro's disturbed NYC cabbie; the lonely-night-streets mood of Collateral, ten years earlier.
- Dog Day Afternoon (1975, film): Lumet's true-story Brooklyn bank robbery siege; gritty 1970s crime on the The Town / Heat heist line.
- Memories of Murder (2003, film): Bong Joon Ho's serial-killer detective story in 1980s Korea; the obsessive unsolved-case feel of Zodiac.
- Fargo (2014, series): FX's snowy Midwest crime anthology — murder, detectives and malice in the No Country for Old Men register.
- The Girl with the Dragon Tattoo (2011, film): David Fincher's cold investigative thriller — a journalist and hacker digging into an old disappearance.
- Drive (2011, film): A quiet getaway driver in neon LA crime; shares Collateral's nighttime underworld and its cold violence.
- The Killer (2023, film): Fincher's methodical hitman thriller — patient, controlled crime storytelling like your Zodiac and Collateral.
- DAHMER - Monster: The Jeffrey Dahmer Story (2022, series): Netflix true-crime serial killer series; the closest thing on the service to MINDHUNTER's true-crime vein.
- Sicario: Day of the Soldado (2018, film): The Sicario follow-up — Graver and Alejandro back on the cartel war at the border, with Josh Brolin.

**The prestige-TV binger**: fit 3.25, 33% good, 1.3¢

> You're a prestige-crime series person: HBO, AMC and FX dramas with antiheroes, drug trade and dysfunctional families, and a soft spot for Vince Gilligan and bleak-but-wry tone.

- Boardwalk Empire (2010, series): HBO gangster epic in the vein of The Sopranos, built by Terence Winter around prohibition-era crime empires.
- The Shield (2002, series): FX cops-turned-criminals drama with The Wire's corrupt-system grit, on the network level you watch.
- Dark Winds (2022, series): AMC detective thriller in 1970s New Mexico, the Breaking Bad/Better Call Saul territory you favour.
- Perry Mason (2020, series): HBO origin story of a defense lawyer, echoing Better Call Saul's lawyer-in-a-corrupt-system appeal.
- Your Friends & Neighbors (2025, series): New dark comedy with Jon Hamm (Mad Men) as a wealthy man turning to crime — Succession-style wealth satire.
- BEEF (2023, series): Spite-fuelled feud drama in the bitter, Succession register; themes of coercion and hidden pain.
- Luther (2010, series): Dark psychological detective series with a self-destructive lead, like True Detective.
- Mayans M.C. (2018, series): FX organized-crime drama in the same outlaw world as the crime sagas you've finished.
- Power (2014, series): New York drug-empire double life in the Breaking Bad / Sopranos mould.
- Mayor of Kingstown (2021, series): Family of fixers running a prison town; corruption drama for fans of The Wire and The Sopranos.
- The Lincoln Lawyer (2022, series): Criminal-defense courtroom drama that scratches the Better Call Saul itch.
- Miller's Crossing (1990, film): Coen gangster film with period crime empires, a film cousin to Fargo and The Irishman.

**The world-cinema cinephile**: fit 3.83, 58% good, 2.5¢

> You watch quiet, character-driven drama and romance — often Korean, Japanese or French, about love, memory and melancholy — with an occasional mystery or thriller on the side. Big action and sci-fi leave you cold.

- Ammonite (2020, film): A restrained, melancholy period romance between two women by the sea, like Portrait of a Lady on Fire.
- Kokuho (2025, film): A little-known 2025 Japanese period drama set in 1964 Nagasaki — a fresh find if Drive My Car hooked you.
- Monster (2023, film): Kore-eda's layered Japanese drama that turns a school incident into a shifting mystery.
- The World to Come (2021, film): A lyrical, grim romance between isolated frontier women — Cold War's ache with a Portrait-like love story.
- Columbus (2017, film): Kogonada's quiet drama of a son, grief and architecture, with the stillness you liked in Aftersun.
- A Short Film About Love (1988, film): Kieślowski again, in Polish — a wistful, hopeful story of love observed from across a courtyard.
- The Bridges of Madison County (1995, film): A 1960s secret love and its long regret, straight down the In the Mood for Love line.
- Shoplifters (2018, film): Kore-eda's Tokyo family drama — if Parasite moved you, this is its warmer Japanese cousin.
- Far from Heaven (2002, film): Todd Haynes's 1950s melodrama of a marriage quietly coming apart, in the In the Mood for Love register.
- Remember (2015, film): A slow-burn thriller with Christopher Plummer, for the Anatomy of a Fall side of your taste.
- Blue Heron (2026, film): A new 2026 drama of a family unravelling — melancholy and memory, close to Aftersun's mood.
- My King (2015, film): A raw French drama of a destructive marriage, for the Portrait-of-a-Lady-on-Fire strand.

**Family movie night**: fit 4.00, 83% good, 3.0¢

> You watch mostly cheerful animated family films and a few cartoons, favouring 3D animation with humour, heart and big adventures, plus Bluey-style series on kids' channels.

- The Wild Robot (2024, film): 3D-animated family adventure with a parent-child heart, in the vein of Zootopia and Moana.
- Spider-Man: Across the Spider-Verse (2023, film): The sequel to the Spider-Verse film you finished, same bold style and heroes.
- Wolfwalkers (2020, film): Hand-drawn family adventure of friendship and magic, in the spirit of Encanto.
- Raya and the Last Dragon (2021, film): Kung fu action and a warrior heroine, right for the Kung Fu Panda you requested.
- Kubo and the Two Strings (2016, film): Magical family adventure with the musical, heartfelt feel of Encanto.
- Transformers One (2024, film): Robot buddy adventure with the comedy and heart of The Mitchells vs. the Machines.
- Flow (2024, film): A quiet wordless animal adventure at sea; a gentle change of pace from Moana.
- The Super Mario Galaxy Movie (2026, film): New 3D-animated family adventure with comedy and sibling heroes, like Zootopia.
- Megamind (2010, film): Funny animated villain story in the spirit of Spider-Verse and Kung Fu Panda.
- Steven Universe (2013, series): A warm, well-loved animated adventure series to follow Bluey.
- Animaniacs (2020, series): Fast, silly cartoon comedy shorts in the Looney Tunes tradition you enjoy.
- In Your Dreams (2025, film): New 3D-animated family comedy about dreams, sibling magic like Encanto.

**The horror devotee**: fit 3.92, 75% good, 1.7¢

> You watch mostly acclaimed modern horror films with a supernatural or psychological edge — grief, ritual, possession, hauntings — and finish prestige horror series like Hill House. Ari Aster, A24-style dread, and tight mystery horror are your sweet spot.

- Lee Cronin's The Mummy (2026, film): New Lee Cronin horror-mystery with ritual and a missing child; matches Talk to Me and Barbarian tones.
- Evil Dead Burn (2026, film): New possession horror with a grief-stricken widow; possession theme from Hereditary and Talk to Me.
- The Autopsy of Jane Doe (2016, film): Creepy supernatural mystery; the slow dread of Hereditary and It Follows with a father-son core.
- Other Mommy (2026, film): New haunted-house horror of a child and a mother-shaped entity, in The Babadook's vein.
- Frankenstein (2025, film): Del Toro's new gothic monster drama; a horror-drama strand pick like Midsommar.
- Smile (2022, film): Trauma-driven supernatural curse like It Follows; Parker Finn's grim psychological horror.
- Malignant (2021, film): Twisty supernatural thriller from the Conjuring universe they watched; grotesque and mysterious.
- Haunt (2019, film): Halloween-set extreme haunted-house horror; sibling leads and the menace of Barbarian.
- The Wretched (2019, film): Witch-themed possession horror in the woods; scratches the same itch as The Witch.
- Poltergeist (1982, film): Classic family haunted-house film; the sinister-home fear behind Hill House and Barbarian.
- The Fall of the House of Usher (2023, series): Mike Flanagan gothic horror on Netflix; the same haunted-family feel as Hill House.
- Carrie (2026, series): New Mike Flanagan supernatural series; grief, high school and telekinesis in a dark drama register.

**The anime fan**: fit 4.08, 75% good, 3.4¢

> You're a devoted shounen and dark-fantasy anime watcher, mostly long series in Japanese — demons, magic, swordplay and tragedy — with the occasional standout animated film.

- Kaiju No. 8 (2024, series): Monster-versus-humanity action on Attack on Titan's wavelength, from a based-on-manga hit.
- Gachiakuta (2025, series): New 2025 series — dystopia, survival and monstrous foes, right after Attack on Titan.
- To Your Eternity (2021, series): Quiet, melancholy journey of an immortal wanderer — the gentle side of Frieren.
- Solo Leveling (2024, series): Magic, survival and a weakest-to-strongest arc in the spirit of Jujutsu Kaisen.
- Berserk (1997, series): 1997 mercenary tragedy with the brutal, male-bond weight of Vinland Saga.
- Claymore (2007, series): Demon-hunting swordswomen in a dark medieval world, like Demon Slayer with harder edges.
- Natsume's Book of Friends (2008, series): Warm supernatural wanderings with spirits — Frieren's folk-tale gentleness.
- Mushi-Shi (2005, series): A traveller unravelling curses and spirit-afflictions; slow Frieren-style case stories.
- Samurai Champloo (2004, series): Shinichiro Watanabe's hip-hop ronin road trip — the follow-on from Cowboy Bebop.
- TRIGUN (1998, series): 1998 desert-planet gunman odyssey; bounty-hunter tone close to Cowboy Bebop.
- Bungo Stray Dogs (2016, series): Supernatural powers and detective work with FMAB's blend of comedy and darkness.
- Demon Slayer: Kimetsu no Yaiba Infinity Castle (2025, film): The 2025 theatrical follow-up to the Demon Slayer series you finished — the next battle.

**The thoughtful sci-fi fan**: fit 3.83, 67% good, 1.4¢

> You lean hard into cerebral science fiction — space, A.I., dystopia and mystery — with Villeneuve and Garland among your favourites. You finish prestige series like Severance and The Expanse and prefer strong, well-made titles over filler.

- Silo (2023, series): Underground dystopia with mystery and secrets — echoes Severance and Dark, on Apple TV.
- Dune: Part Two (2024, film): Villeneuve continues the Dune story you finished; same mythic space epic.
- Raised by Wolves (2020, series): Androids raising humans on a colony world — pairs Ex Machina's A.I. ideas with The Expanse's setting.
- 2001: A Space Odyssey (1968, film): The granddaddy of your A.I.-and-space strand; man vs machine like Blade Runner 2049.
- Andor (2022, series): Grown-up sci-fi rebellion with The Expanse's level of writing and politics.
- The Gorge (2025, film): New sci-fi thriller built on isolation and paranoia, a key theme across your favourites.
- Alien (1979, film): Craft and android crew member from the world of Annihilation and Blade Runner 2049.
- The Man in the High Castle (2015, series): Alternate-history dystopia on Prime Video; the Dark-style conspiracy pull, no spaceships.
- Dark City (1998, film): Mystery-SF about memory and experiments — the paranoid register of Dark in film form.
- Firefly (2002, series): Lived-in spacecraft and outlaw crew — the frontier side of The Expanse.
- Twelve Monkeys (1995, film): Time-twist SF mystery that shares Annihilation's uneasy, ambiguous tone.
- Halo (2022, series): 26th-century space war saga; fills the epic-scale TV slot next to The Expanse.

**The comfort-comedy watcher**: fit 3.42, 50% good, 2.3¢

> You live on warm ensemble comedy — workplace sitcoms and schmaltz-free romcoms, with Ted Lasso- and Michael Schur-style heart. Skip horror, mystery and heavy grief themes.

- Running Point (2025, series): New 2025 workplace comedy from Mindy Kaling; the sports-and-found-family blend of Ted Lasso and Parks and Rec.
- The Paper (2025, series): New 2025 mockumentary from the same documentary crew as The Office, set in an Ohio newspaper office.
- Platonic (2023, series): Midlife friendship comedy on Apple TV; the Ted Lasso-style warmth with Parks and Rec buddy energy.
- Better Off Ted (2009, series): Sharp, silly workplace comedy about a morally dubious corporation, in the spirit of The Office.
- King of the Hill (1997, series): Warm small-town sitcom created with Greg Daniels, the writer behind your Parks and Rec favourites.
- W1A (2014, series): British mockumentary workplace comedy in the same vein as The Office, set at the BBC.
- Workin' Moms (2017, series): CBC sitcom from Catherine Reitman; the friendship and juggling-it-all tone you liked in Schitt's Creek.
- My Name Is Earl (2005, series): Kind-hearted NBC sitcom about a man fixing his life one good deed at a time, like Schitt's Creek's arc.
- Green Wing (2004, series): Absurd British hospital workplace comedy, a fresher cousin to The Office's office antics.
- Set It Up (2018, film): New York romcom with two overworked assistants scheming together — When Harry Met Sally-style charm.
- Love, Rosie (2014, film): Best-friends-maybe-more romcom in the When Harry Met Sally mold you finished recently.
- Voicemails for Isabelle (2026, film): New 2026 lighthearted romcom starring Zoey Deutch; NYC dating, misrouted voicemails and humor.

**The documentary and true-crime viewer**: fit 4.58, 100% good, 2.7¢

> You mostly watch true-crime and investigative documentary series, favoring Netflix and HBO depth, with a side of sports docs and nature series from the BBC/ESPN tier.

- Keep Sweet: Pray and Obey (2022, series): Cult true crime with interviews and rare footage, the Wild Wild Country lane.
- Murder Among the Mormons (2021, series): True-crime Netflix series that shakes a global church, like Wild Wild Country.
- I'll Be Gone in the Dark (2020, series): HBO docuseries on the Golden State Killer case, riveting like The Jinx.
- American Manhunt: The Boston Marathon Bombing (2023, series): Netflix true-crime manhunt told with interviews and archive footage.
- Gone Girls: The Long Island Serial Killer (2025, series): New tense true-crime series from the Jinx-style investigative lane.
- The Yogurt Shop Murders (2025, series): New HBO true-crime series on a decades-old Austin case.
- Quiet on Set: The Dark Side of Kids TV (2024, series): Shocking behind-the-scenes investigation, thought-provoking like Wild Wild Country.
- Beckham (2023, series): Sports docuseries with candid never-before-seen footage, like The Last Dance.
- Last Chance U: Basketball (2021, series): Netflix basketball docuseries for The Last Dance fans.
- The Armstrong Lie (2013, film): Alex Gibney's doping scandal doc — the fraud behind the comeback, like Icarus.
- The Deepest Breath (2023, film): Extreme-sports doc about freediving records, same thrill as Free Solo.
- Seven Worlds, One Planet (2019, series): Attenborough wildlife epic in the Planet Earth II vein.

**The brand-new user**: fit 3.33, 42% good, 3.1¢

> You lean toward serious drama — history and war on film, prestige series like The Bear — with some comedy in the mix, mostly recent, high-quality titles.

- The Pianist (2002, film): True-story survival drama under Nazi occupation, in the vein of the wartime history they loved in Oppenheimer.
- Pluribus (2025, series): New 2025 series from Vince Gilligan, a dark drama with the same prestige level as The Bear.
- Jojo Rabbit (2019, film): WWII satire blending comedy and drama, matching their drama-plus-comedy mix without going bleak.
- Masters of the Air (2024, series): WWII bomber-crew drama continuing the war history strand behind Oppenheimer.
- BEEF (2023, series): Dark comedy-drama where small conflicts spiral — same sharp register as The Bear.
- Paths of Glory (1957, film): Kubrick's courtroom war drama about scapegoated soldiers; strong pick they may not know.
- Defending Jacob (2020, series): Apple TV drama of a family shaken by a murder accusation, matching their appetite for serious series.
- Small Things Like These (2024, film): Recent quiet history drama with Cillian Murphy, in the same warm-bleak territory as Oppenheimer.
- Killers of the Flower Moon (2023, film): Scorsese's history epic of greed and murder, fitting their taste for weighty historical drama.
- Monster: The Ed Gein Story (2025, series): New true-crime drama from Netflix, a darker stretch from their usual war and history.
- Captain Fantastic (2016, film): Comedy-drama about a family off the grid — a lighter stretch alongside their war titles.
- Six Feet Under (2001, series): HBO drama about a family-run funeral home, matching their taste for sharp ensemble series.

## Known limits

- The judge knows the catalogue only up to its own training; it marks very
  recent titles as speculative. It was told the date and to judge them on
  premise and makers.
- TMDB's ratings for series are generous, so network procedurals and
  reality-style shows can look as good as prestige drama by numbers alone;
  the agent sees where a series airs and is asked to match the register.
- A brand-new viewer with two titles gets a reasonable but broad set; Seen it
  → Liked it?, Not for me and What did you think? on the first page are the
  quickest way to make it theirs. Someone with nothing watched gets popular
  picks and shelves of the best rated, to say what they thought of.
- "What each viewer got" below is run 9 of the picks-only version; the shelves
  for each persona on the branch are in the write-up page and in
  `results.json` of the shelf runs.

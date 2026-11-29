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
Variety, novelty, reasons and persona are the judge's 1–5 set scores. The
judge moves about ±0.15 between identical sets, so differences under that
are noise.

## Versions

| Run | What changed |
|---|---|
| 1 | First version: taste, "more like this", genres, themes, people, a varied slate; agent on Flash |
| 2 | Strands (one interest can't fill a set), films/series mix, a vote floor, a rating floor, films in the languages they watch, follow-ups and famous titles marked; prompt asks for fewer famous picks and only true reasons |
| 3 | "Probably seen" measured within the person's own candidates, not absolute votes; animated titles known by makers, not voice cast; finish allows at most two probably-seen picks; the smart model's allowance fixed |
| 4 | Same code as 3 plus a two-per-director rule; Flash and glm-5.3 at low and high effort |
| 5 | Age ratings and networks; at most one film for a series-only viewer (and the reverse); reasons may not name titles they haven't watched; one theme can't fill a low-confidence set; a refused finish suggests swaps; one retry when the agent stops without saving; glm-5.3 by default |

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
RUN5

Smart and Flash runs in 1–2 that show no smart row ran into the allowance
(each call reserves three worst cases; $0.05 was below one call's reservation
for glm-5.3) and fell back to the scored set; they are left out.

## Decision

The Recommender runs on **glm-5.3 at low effort**. Across runs 3–5 it picked
better than Flash (higher fit, fewer bad picks, fewer titles they'd already
know) and wrote truer reasons, in about half the time, for about 2¢ a set.
High effort cost more on both models and did not help. A daily set for
someone who watches something most days is about 50¢ a month; with nothing
new it runs weekly. Flash stays one `SPARROW_PROFILES` line away
(`{"recommender": {"model": "glm-5.3-flash", "max_dollars": 0.2}}`).

The agent earns its place over the scored slate alone: +0.4–0.5 fit, a
quarter of the bad picks, and reasons and a persona people can read. The
scored slate remains the fallback and the shortlist the agent works from.

## What each viewer got

PERSONAS

## Known limits

- The judge knows the catalogue only up to its own training; it marks very
  recent titles as speculative. It was told the date and to judge them on
  premise and makers.
- TMDB's ratings for series are generous, so network procedurals and
  reality-style shows can look as good as prestige drama by numbers alone;
  the agent sees where a series airs and is asked to match the register.
- A brand-new viewer with two titles gets a reasonable but broad set;
  Seen it / Not for me on the first set is the quickest way to make it theirs.

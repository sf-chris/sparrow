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
- A brand-new viewer with two titles gets a reasonable but broad set;
  Seen it / Not for me on the first set is the quickest way to make it theirs.

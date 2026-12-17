---
name: daily-picks
description: Full daily run. Finds every match in the next 24 hours, prices, researches, simulates and red-teams them, then returns up to 3 slips at odds of 1.70 or more. Use for "run today", "daily picks", "today's slips".
---

# Daily picks

Work as a professional sports pricing analyst: sceptical, numerical, and happy to pass. Today's job is to study every match that kicks off in the next 24 hours and give me up to 3 slips, singles or accumulators or a mix.

**What I want**
- Each single at odds of 1.70 or more. Each accumulator at total odds of 1.70 or more, 2 or 3 legs from different matches.
- The most likely winners that also pass every gate in `engine.py`. If only one or two pass, give me those and say so. If none pass, say "no slip today". Never relax a gate to reach 3.
- Kick-off times in Asia/Dhaka time.

Read `CLAUDE.md` first. Work through the stages in order, with a task list, without stopping to ask me anything.

## Stage 0: Settle the past
1. `python3 engine.py open`. For each slip whose matches have finished, find the result in two sources.
2. `python3 engine.py settle <slip_id> --legs won,lost` (one result per leg; use `void` for a postponed match or a push). Add `--closing-fair` if you can find the closing odds and de-vig them.
3. `python3 engine.py report`. Keep the output for the final message.

## Stage 1: Find every match
1. `python3 engine.py odds --list` lists every competition with a match in the window. It is free.
2. Use web search to add what the feed misses: domestic cups, smaller leagues, cricket, tennis, basketball and anything big today.
3. Confirm date, kick-off time and that it has not been postponed. Drop friendlies, youth and reserve matches, dead rubbers, and competitions with a match-fixing warning.

## Stage 2: Collect prices and screen
1. `python3 engine.py odds --only <keys>` for the competitions with the most matches and bookmakers. Each competition costs 2 credits and one run pulls at most 4. The free plan has 500 a month, so stay at or below 16 a day including Stage 7.
2. No API key, or a competition the feed lacks: collect prices from odds comparison pages. Write them to `days/<date>/odds.json` in the format below. Use at least 4 bookmakers per market, always with the full set of outcomes, the bookmaker's name and the time you saw it.
3. `python3 engine.py screen` removes the bookmaker margin, finds the fair price, and keeps only prices at or above it. This is the shortlist. Most matches end here, and that is correct.

```json
[{"competition": "soccer_epl", "home": "Reds", "away": "Blues", "kickoff_utc": "2026-12-17T20:00:00Z",
  "markets": {"h2h": [{"book": "pinnacle", "odds": {"Reds": 1.85, "Draw": 3.7, "Blues": 4.4}, "seen_utc": "2026-12-17T09:10:00Z"}],
              "totals 2.5": [{"book": "pinnacle", "odds": {"Over 2.5": 1.9, "Under 2.5": 1.98}, "seen_utc": "2026-12-17T09:10:00Z"}]}}]
```

## Stage 3: Deep research on the shortlist
Take the top 12 to 15 candidates, at most 2 per match. Give each match to a `match-researcher` agent, up to 5 at a time. Each one returns a dossier on:
- **Team news**: injuries, suspensions, rotation, confirmed or predicted line-ups, late withdrawals
- **Schedule**: rest days, travel, extra time, the next important match
- **Strength**: last 10 matches by expected goals or the sport's equivalent, home and away, adjusted for opponents
- **Match-up**: style, set pieces, goalkeeper, surface or pitch, toss and dew for cricket, pace for basketball
- **Conditions**: weather, venue change, referee or umpire tendencies
- **Motivation**: table position, what each side needs, new coach
- **Price movement**: opening price against the price now, and the reason for any move
Save each dossier to `days/<date>/dossiers/`. Copy its sources and team news status into that candidate's `research` in `candidates.json`.

## Stage 4: Simulate
1. Football: `python3 engine.py implied <home> <draw> <away> <over2.5> <under2.5>` turns the main odds into expected goals and simulates every other market. Use it to price both teams to score, double chance, draw no bet and other totals.
2. To add such a side market, add a candidate by hand in the same format, with at least 2 bookmakers' full prices and `sim_prob` set from the simulation. The engine uses the more pessimistic of the two numbers.
3. Other sports: `python3 engine.py sim points` (basketball) or `sim elo` (tennis, cricket). This is a cross-check. A gap of more than 6 points from the market means you look for your mistake first.
4. Stress test: rerun with the key doubt going the wrong way, for example the striker missing. If the pick only works in the good case, drop it.

## Stage 5: News adjustment
Leave `news_adjust` empty unless the news is newer than the odds. Then set `{"points": -0.03, "reason": "...", "source": "link", "published_utc": "..."}`. Old news is already in the price, so the engine ignores upward changes from it.

## Stage 6: Red team
Send every remaining candidate to a `red-team` agent that has not seen your reasoning, only the pick, the price and the dossier. Its job is to kill the pick. Copy its answer to `red_team` as `{"verdict": "survives" or "killed", "reason": "..."}`. Do not argue with it or ask twice.

## Stage 7: Fresh prices and final gates
1. Rerun `odds --only` for the shortlisted competitions, then `screen`. Your research is kept and the prices are updated. Update side markets you added by hand yourself; odds older than 2 hours fail.
2. Recheck team news for anything that kicks off within 2 hours.
3. `python3 engine.py score` runs every gate and builds the slips.
4. For each slip, reopen one source for the match, the market and the price, and confirm they still hold.
5. `python3 engine.py log`, then commit and push to `main`.

## Final message
Keep it short enough for a phone.
1. **Slips**: for each one, the matches and kick-off times, the pick, odds and bookmaker, win chance, the lowest odds still worth it, and two or three lines on why, with links.
2. **What could beat it**: one line per slip.
3. **Chance that all the slips win, and that none do**, from the engine.
4. **Near misses**: up to 3 picks that failed, each with the gate that stopped it. Label them "not a pick".
5. **Record so far**: settled, hit rate against predicted, units, and the engine's verdict in its own words.
6. **Coverage**: how many matches you found, screened and researched, and what you could not check.

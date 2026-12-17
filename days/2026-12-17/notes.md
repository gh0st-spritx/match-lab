# Run 2026-12-17 (started ~08:29 UTC)

Result: no slip today. 0 of 10 candidates passed every gate.

- Feed: 19 competitions, 70 matches in window. Priced 4 (UECL 18, NCAAB 14, NHL 8, Copa del Rey 4) = 44 matches, 8 credits (492 left).
  The Stage 7 refresh was skipped: no candidate survived research, so there was nothing to refresh.
- Data fix: for NHL the feed mixes 2-way moneyline (incl. OT) with European books' 3-way regulation-time prices under `h2h`
  (and their regulation totals under `totals`). That produced fake +10-13% edges. Books quoting a Draw were moved to
  `<market> regulation` (script: split regulation books by match) before screening. Engine bug to fix in `cmd_odds`.
- Researched 7 matches (dossiers/). Every candidate failed the Stage 4 stress test: edges of 0-2% vanish when the key doubt goes wrong.
- Not priced: Euroleague (4), NBA (3), SHL (7), Saudi (2), PWHL, Liiga, NBL, Ekstraklasa, Eliteserien, League Two, EFL Cup, NFL (1).
  The Australia v NZ Test and the BBL match had started before the window opened.

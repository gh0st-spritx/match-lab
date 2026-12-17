#!/usr/bin/env python3
"""Replays the same pricing rule and slip builder on past football seasons. Run `engine.py fetch` first."""
import csv, io
from collections import Counter, defaultdict
from datetime import datetime
import numpy as np
import engine as e

MARKETS = ((("H", "D", "A"), "{}H {}D {}A"), (("O", "U"), "{0}>2.5 {0}<2.5"))


def selections(price):
    """One row per selection: fair chance from the average price, odds taken from `price` (Avg or Max)."""
    for f in sorted(e.DATA.glob("*_*.csv")):
        for r in csv.DictReader(io.StringIO(f.read_bytes().decode("utf-8-sig", "replace"))):
            try:
                h, a = int(float(r["FTHG"])), int(float(r["FTAG"]))
                day = datetime.strptime(r["Date"], "%d/%m/%Y").strftime("%Y-%m-%d")
            except (KeyError, ValueError, TypeError):
                continue
            hit = {"H": h > a, "D": h == a, "A": h < a, "O": h + a > 2.5, "U": h + a < 2.5}
            for names, cols in MARKETS:
                try:
                    avg = [float(r[c]) for c in cols.format(*["Avg"] * 3).split()]
                    got = [float(r[c]) for c in cols.format(*[price] * 3).split()]
                except (KeyError, ValueError, TypeError):
                    continue
                if min(avg) <= 1:
                    continue
                for n, p, o in zip(names, e.devig(avg), got):
                    yield day, f"{r['Div']} {r['HomeTeam']} v {r['AwayTeam']}", n, p, o, hit[n]


def line(name, b):
    if not b:
        return print(f"{name:14s} none")
    r = np.array([o * w - 1 for o, p, w in b])
    print(f"{name:14s} n={len(b):6d}  odds {np.mean([x[0] for x in b]):.2f}  predicted {np.mean([x[1] for x in b]) * 100:.1f}%  "
          f"won {np.mean([x[2] for x in b]) * 100:.1f}%  return {r.mean() * 100:+.1f}% (+/- {196 * r.std() / len(r) ** .5:.1f})")


def run(price):
    days, every = defaultdict(list), []
    for day, match, sel, p, o, won in selections(price):
        if 1.70 <= o <= e.C["max_leg_odds"]:
            every.append((o, p, won))
        if 0 <= p * o - 1 <= e.C["max_ev"] and e.C["min_leg_odds"] <= o <= e.C["max_leg_odds"]:
            days[day].append(dict(match=match, selection=sel, best_odds=o, final_prob=p, ev=p * o - 1, passed=True, won=won))
    line("no method", every)
    bets, wins = {"single": [], "accumulator": []}, Counter()
    for c in days.values():
        c = sorted(c, key=lambda x: -x["ev"])[:25]
        res = {(x["match"], x["selection"]): x["won"] for x in c}
        got = []
        for s in e.make_slips(c):
            got.append(all(res[l["match"], l["selection"]] for l in s["legs"]))
            bets[s["type"]].append((s["odds"], s["prob"], got[-1]))
        if len(got) == 3:
            wins[sum(got)] += 1
    for k, b in bets.items():
        line(k + "s", b)
    line("all slips", bets["single"] + bets["accumulator"])
    n = sum(wins.values())
    if n:
        print(f"{n} days with 3 slips: " + ", ".join(f"{k} won on {wins[k] / n * 100:.0f}%" for k in (3, 2, 1, 0)))


if __name__ == "__main__":
    print("== best price across bookmakers ==")
    run("Max")
    print("\n== average bookmaker price ==")
    run("Avg")

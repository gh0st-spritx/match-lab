#!/usr/bin/env python3
"""Match prediction engine: odds, fair prices, simulation, gates, slips, paper ledger.

It only predicts and keeps score. It never places a bet or touches a bookmaker account.
Run `python3 engine.py <command> --help`.
"""
import argparse, csv, io, json, math, os, sys, urllib.error, urllib.request
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from itertools import combinations
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parent
DATA, DAYS, LEDGER = ROOT / "data", ROOT / "days", ROOT / "ledger.json"
C = json.loads((ROOT / "config.json").read_text())
UTC = timezone.utc
EXCHANGES = ("betfair_ex", "matchbook", "smarkets")


def now():
    return datetime.now(UTC)


def iso(t):
    return t.strftime("%Y-%m-%dT%H:%M:%SZ")


def parse_ts(s):
    t = datetime.fromisoformat(s.replace("Z", "+00:00"))
    return t if t.tzinfo else t.replace(tzinfo=UTC)


def http(url, headers=None, timeout=40):
    req = urllib.request.Request(url, headers={"User-Agent": "match-lab/1.0", **(headers or {})})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read(), {k.lower(): v for k, v in r.headers.items()}


# ------------------------------------------------------------ fair prices
def devig(odds):
    """Fair probabilities from the odds of ALL outcomes of one market (power method)."""
    q = np.array([1.0 / o for o in odds])
    if q.sum() <= 1:
        return (q / q.sum()).tolist()
    lo, hi = 1.0, 5.0
    for _ in range(60):
        k = (lo + hi) / 2
        lo, hi = (k, hi) if (q ** k).sum() > 1 else (lo, k)
    p = q ** hi
    return (p / p.sum()).tolist()


def consensus(books, sel):
    """Fair probability across bookmakers, best takeable price, and how many prices were usable."""
    fair, weight, best, best_book, seen = [], [], 0.0, None, []
    for b in books:
        o, key = b["odds"], b["book"].lower().replace(" ", "_")
        if sel not in o or len(o) < 2 or min(o.values()) <= 1 or not 0.97 <= sum(1 / v for v in o.values()) <= 1.20:
            continue                                            # incomplete market or a typo
        fair.append(devig(list(o.values()))[list(o).index(sel)])
        weight.append(3 if key in C["sharp_books"] else 1)
        seen.append(parse_ts(b["seen_utc"]))
        price = 1 + (o[sel] - 1) * (1 - C["exchange_commission"]) if key.startswith(EXCHANGES) else o[sel]
        if price > best and (not C["my_books"] or key in C["my_books"]):
            best, best_book = round(price, 3), b["book"]
    if not fair:
        return None
    return {"prob": float(np.average(fair, weights=weight)), "n": len(fair), "best": best, "book": best_book, "oldest": min(seen)}


# ------------------------------------------------------------ simulation
def score_grid(lh, la, rho=-0.05, K=11):
    """Exact score probabilities: what endless simulated matches converge to. Works on many draws at once."""
    lh, la = np.atleast_1d(lh).astype(float), np.atleast_1d(la).astype(float)
    k, f = np.arange(K), np.array([math.factorial(i) for i in range(K)], float)
    g = (np.exp(-lh)[:, None] * lh[:, None] ** k / f)[:, :, None] * (np.exp(-la)[:, None] * la[:, None] ** k / f)[:, None, :]
    g[:, 0, 0] *= 1 - lh * la * rho
    g[:, 0, 1] *= 1 + lh * rho
    g[:, 1, 0] *= 1 + la * rho
    g[:, 1, 1] *= 1 - rho
    return g / g.sum((1, 2), keepdims=True)


def football_markets(g):
    i, j = np.indices(g.shape[1:])
    S = lambda m: (g * m).sum((1, 2))
    H, D, A, B = S(i > j), S(i == j), S(i < j), S((i > 0) & (j > 0))
    out = {"home": H, "draw": D, "away": A, "home_or_draw": H + D, "away_or_draw": A + D, "home_or_away": H + A,
           "dnb_home": H / (H + A), "dnb_away": A / (H + A), "btts_yes": B, "btts_no": 1 - B}
    for t in (0.5, 1.5, 2.5, 3.5, 4.5):
        out[f"over_{t}"], out[f"under_{t}"] = S(i + j > t), S(i + j < t)
    for t in (0.5, 1.5, 2.5):
        out[f"home_over_{t}"], out[f"away_over_{t}"] = S(i > t), S(j > t)
    return out


def implied_goals(p_home, p_away, p_over25):
    """Expected goals that reproduce the market's own fair 1X2 and over 2.5 prices."""
    lo, hi, step, best = np.array([0.15, 0.15]), np.array([4.5, 4.5]), 0.15, None
    while step > 0.004:
        a, b = np.meshgrid(np.arange(lo[0], hi[0], step), np.arange(lo[1], hi[1], step), indexing="ij")
        a, b = a.ravel(), b.ravel()
        m = football_markets(score_grid(a, b))
        n = int(((m["home"] - p_home) ** 2 + (m["away"] - p_away) ** 2 + (m["over_2.5"] - p_over25) ** 2).argmin())
        best = np.array([a[n], b[n]])
        lo, hi, step = np.maximum(best - 1.5 * step, 0.05), best + 1.6 * step, step / 5
    return float(best[0]), float(best[1])


def sim_football(lh, la, draws=4000, rel_sd=0.07, seed=7):
    """Simulate over uncertain expected goals; p10 and p90 show how far each chance could move."""
    z = np.random.default_rng(seed).normal(0, rel_sd, (2, draws))
    m = football_markets(score_grid(lh * np.exp(z[0]), la * np.exp(z[1])))
    return {k: {"prob": round(float(v.mean()), 4), "p10": round(float(np.quantile(v, .1)), 4),
                "p90": round(float(np.quantile(v, .9)), 4)} for k, v in m.items()}


def sim_points(home, away, sd_margin, sd_total, spreads, totals, draws=200000, seed=7, rating_sd=2.0):
    """Basketball and similar: expected points in, win / spread / total chances out."""
    rng = np.random.default_rng(seed)
    margin = rng.normal(home - away, math.hypot(sd_margin, rating_sd), draws)
    total = rng.normal(home + away, math.hypot(sd_total, rating_sd), draws)
    out = {"home": (margin > 0).mean(), "away": (margin < 0).mean()}
    for x in spreads:
        out[f"home {x:+g}"] = (margin + x > 0).mean()
    for x in totals:
        out[f"over {x:g}"], out[f"under {x:g}"] = (total > x).mean(), (total < x).mean()
    return {k: round(float(v), 4) for k, v in out.items()}


def sim_elo(a, b, rating_sd=45, best_of=None, draws=100000, seed=7):
    """Tennis, cricket and other two-way sports: ratings in, win chance out. best_of adds set markets."""
    p = 1 / (1 + 10 ** (-np.random.default_rng(seed).normal(a - b, rating_sd * 2 ** .5, draws) / 400))
    out = {"a": p.mean(), "b": 1 - p.mean(), "a_p10": np.quantile(p, .1), "a_p90": np.quantile(p, .9)}
    if best_of in (3, 5):
        n, s = best_of // 2 + 1, np.linspace(0.01, 0.99, 981)
        sp = np.interp(p, sum(math.comb(n - 1 + k, k) * s ** n * (1 - s) ** k for k in range(n)), s)
        out["a_straight_sets"], out["a_wins_a_set"] = (sp ** n).mean(), (1 - (1 - sp) ** n).mean()
    return {k: round(float(v), 4) for k, v in out.items()}


# ------------------------------------------------------------ gates
def news_points(c, oldest_price):
    """News moves the number only a little, and upward only if it is newer than the odds."""
    n = c.get("news_adjust") or {}
    x = float(n.get("points", 0))
    if x > 0:
        fresh = n.get("published_utc") and parse_ts(n["published_utc"]) > oldest_price
        return min(x, C["max_news_up"]) if fresh and n.get("source") else 0.0
    return max(x, -C["max_news_down"])


def score_candidate(c, t=None):
    t, fails, flags = t or now(), [], []
    k = consensus(c.get("books", []), c["selection"])
    if not k:
        return {**c, "passed": False, "fails": ["no usable bookmaker prices"], "flags": []}
    need = C["min_books_with_sim"] if c.get("sim_prob") else C["min_books"]
    if k["n"] < need:
        fails.append(f"only {k['n']} usable bookmaker prices (need {need})")
    if not k["best"]:
        return {**c, "passed": False, "fails": ["none of your bookmakers offers it"], "flags": []}
    p = k["prob"]
    if c.get("sim_prob"):                                       # side markets: take the more pessimistic number
        if abs(c["sim_prob"] - p) > 0.06:
            flags.append(f"simulation {c['sim_prob']:.3f} and market {p:.3f} disagree: check the line and the teams")
        p = min(p, c["sim_prob"])
    adj = news_points(c, k["oldest"])
    p = min(max(p + adj, 0.01), 0.99)
    ev, ko, age = p * k["best"] - 1, parse_ts(c["kickoff_utc"]), (t - k["oldest"]).total_seconds() / 60
    if not t < ko <= t + timedelta(hours=C["window_hours"]):
        fails.append("kick-off is outside the 24 hour window")
    if age > C["max_odds_age_min"]:
        fails.append(f"odds are {age:.0f} minutes old")
    if not C["min_leg_odds"] <= k["best"] <= C["max_leg_odds"]:
        fails.append(f"odds {k['best']} outside {C['min_leg_odds']} to {C['max_leg_odds']}")
    if ev < 0:
        fails.append(f"no value ({ev * 100:+.1f}%)")
    if ev > C["max_ev"]:
        fails.append(f"value {ev * 100:+.1f}% is too good: stale price, wrong line or wrong match")
    r, red = c.get("research") or {}, c.get("red_team") or {}
    if len(set(r.get("sources", []))) < C["min_sources"]:
        fails.append(f"fewer than {C['min_sources']} sources")
    if r.get("team_news") not in ("confirmed", "predicted", "not_applicable"):
        fails.append("team news not checked")
    if red.get("verdict") != "survives":
        fails.append("red team: " + (red.get("reason") or "no verdict yet"))
    return {**c, "market_prob": round(k["prob"], 4), "news_applied": round(adj, 4), "final_prob": round(p, 4), "best_odds": k["best"],
            "best_book": k["book"], "books_used": k["n"], "ev": round(ev, 4), "passed": not fails, "fails": fails, "flags": flags}


LEG = ("id", "match", "competition", "kickoff_utc", "market", "selection", "best_odds", "best_book", "final_prob", "ev")


def make_slips(scored):
    """Singles at min_odds or longer and accumulators whose total reaches min_odds, most likely winners first."""
    legs, slips = [c for c in scored if c["passed"]], []
    for n in range(1, C["max_legs"] + 1):
        for combo in combinations(legs, n):
            if len({c["match"] for c in combo}) < n:            # same-match legs are linked: never multiply them
                continue
            odds = math.prod(c["best_odds"] for c in combo)
            if odds < C["min_odds"] or (n > 1 and min(odds / c["best_odds"] for c in combo) >= C["min_odds"]):
                continue                                        # too short, or a leg that only adds risk
            p = math.prod(c["final_prob"] for c in combo)
            if p * odds - 1 >= C["min_ev"]:
                slips.append({"type": "single" if n == 1 else "accumulator", "odds": round(odds, 3), "prob": round(p, 4),
                              "ev": round(p * odds - 1, 4), "min_odds_to_accept": round(math.ceil(max(C["min_odds"], (1 + C["min_ev"]) / p) * 100) / 100, 2),
                              "legs": [{k: c.get(k) for k in LEG} for c in combo]})
    out, used = [], set()
    for s in sorted(slips, key=lambda s: (-s["prob"], -s["ev"])):
        m = {l["match"] for l in s["legs"]}
        if not m & used:                                        # one match can never sink two slips
            out.append(s)
            used |= m
        if len(out) == C["max_slips"]:
            break
    return out


# ------------------------------------------------------------ ledger
def load_ledger():
    return json.loads(LEDGER.read_text()) if LEDGER.exists() else []


def ledger_report(L):
    S = [s for s in L if s["result"] in ("won", "lost")]
    if not S:
        return {"settled": 0, "open": sum(s["result"] is None for s in L), "verdict": "No settled picks yet."}
    n, prof = len(S), np.array([s["returned"] - 1 for s in S])
    se = float(prof.std(ddof=1)) / n ** .5 if n > 1 else 9.9
    lo, hi = float(prof.mean()) - 1.96 * se, float(prof.mean()) + 1.96 * se
    clv = [l["best_odds"] * l["closing_fair"] - 1 for s in S for l in s["legs"] if l.get("closing_fair")]
    verdict = (f"Only {n} settled picks: too few to separate skill from luck (look again at 200)." if n < 200 else
               "Profit is beyond normal luck so far." if lo > 0 else
               "Losses are beyond normal bad luck: stop and rework the method." if hi < 0 else
               "No proven edge: luck alone could produce this result.")
    return {"settled": n, "open": sum(s["result"] is None for s in L), "won": sum(s["result"] == "won" for s in S),
            "hit_rate": round(float(np.mean([s["result"] == "won" for s in S])), 3),
            "predicted_hit_rate": round(float(np.mean([s["prob"] for s in S])), 3), "units": round(float(prof.sum()), 2),
            "roi": round(float(prof.mean()), 4), "roi_95_range": [round(lo, 3), round(hi, 3)],
            "avg_closing_line_value": round(float(np.mean(clv)), 4) if clv else None, "verdict": verdict}


# ------------------------------------------------------------ commands
def api_headers():
    k = os.environ.get("ODDS_API_KEY")                          # not needed when the key is a network secret
    return {"x-api-key": k} if k else {}


def day_file(a, name):
    (DAYS / a.date).mkdir(parents=True, exist_ok=True)
    return DAYS / a.date / name


def cmd_doctor(a):
    print("OK   python", sys.version.split()[0], "| numpy", np.__version__, "| ledger entries", len(load_ledger()))
    for name, url in (("the-odds-api.com (live odds)", "https://api.the-odds-api.com/v4/sports/"),
                      ("football-data.co.uk (history for the backtest)", "https://www.football-data.co.uk/fixtures.csv")):
        try:
            http(url, api_headers() if "odds-api" in url else None, 20)
            print("OK  ", name)
        except urllib.error.HTTPError as e:
            why = {401: "reachable, but no valid API key yet", 403: "blocked: add the domain to the environment's allowed list"}
            print("WARN", name, "-", why.get(e.code, f"HTTP {e.code}"))
        except Exception as e:
            print("WARN", name, "-", e)


def cmd_fetch(a):
    """Past results with opening, best and closing odds from football-data.co.uk."""
    DATA.mkdir(exist_ok=True)
    y0, jobs = now().year - (now().month < 7), []
    for i in range(a.seasons):
        s = f"{(y0 - i) % 100:02d}{(y0 - i + 1) % 100:02d}"
        jobs += [(s, lg) for lg in C["backtest_leagues"] if i == 0 or not (DATA / f"{s}_{lg}.csv").exists()]

    def get(job):
        try:
            (DATA / "{}_{}.csv".format(*job)).write_bytes(http("https://www.football-data.co.uk/mmz4281/{}/{}.csv".format(*job))[0])
        except Exception as e:
            return f"{job}: {e}"
    with ThreadPoolExecutor(6) as pool:
        bad = [x for x in pool.map(get, jobs) if x]
    print(f"downloaded {len(jobs) - len(bad)} files, {len(bad)} failed", *bad[:3], sep="\n  ")


def cmd_odds(a):
    """Every match in the next 24 hours. Listing is free; odds cost 1 credit per market, region and competition."""
    H, base = api_headers(), "https://api.the-odds-api.com/v4/sports"
    span = f"commenceTimeFrom={iso(now())}&commenceTimeTo={iso(now() + timedelta(hours=C['window_hours']))}"
    plan = []
    for s in json.loads(http(base + "/", H)[0]):
        if not s["active"] or s["has_outrights"] or (a.only and not s["key"].startswith(tuple(a.only.split(",")))):
            continue
        n = len(json.loads(http(f"{base}/{s['key']}/events?{span}", H)[0]))
        if n:
            plan.append((n, s["key"]))
    plan.sort(reverse=True)
    print(*[f"{n:3d} matches  {k}" for n, k in plan], sep="\n")
    if a.list:
        return
    out, left = [], "?"
    for _, key in plan[:a.max_competitions]:
        body, hd = http(f"{base}/{key}/odds/?regions={a.regions}&markets={a.markets}&oddsFormat=decimal&{span}", H)
        left = hd.get("x-requests-remaining", "?")
        for e in json.loads(body):
            mk = defaultdict(list)
            for b in e["bookmakers"]:
                for m in b["markets"]:
                    if m["key"].endswith("_lay"):
                        continue
                    groups = defaultdict(dict)
                    for o in m["outcomes"]:
                        pt = o.get("point")
                        if pt is not None and pt * 2 % 1:       # quarter lines settle in halves: skip them
                            continue
                        name = o["name"] if pt is None else f"{o['name']} {pt:+g}" if m["key"] == "spreads" else f"{o['name']} {pt:g}"
                        groups[m["key"] if pt is None else f"{m['key']} {abs(pt):g}"][name] = o["price"]
                    for g, od in groups.items():
                        mk[g].append({"book": b["key"], "odds": od, "seen_utc": m.get("last_update") or iso(now())})
            out.append({"competition": e["sport_key"], "home": e["home_team"], "away": e["away_team"],
                        "kickoff_utc": e["commence_time"], "markets": mk})
    day_file(a, "odds.json").write_text(json.dumps(out, indent=1))
    print(f"\nsaved {len(out)} matches to days/{a.date}/odds.json | API credits left: {left}")


def screen(odds, old=()):
    """Turn raw odds into a shortlist: only prices at or above fair value are worth researching."""
    prev, out = {c["id"]: c for c in old}, []
    for e in odds:
        match, mk, sim = f"{e['home']} v {e['away']}", e["markets"], {}
        if e["competition"].startswith("soccer") and "h2h" in mk and "totals 2.5" in mk:
            x = [consensus(mk["h2h"], e["home"]), consensus(mk["h2h"], e["away"]), consensus(mk["totals 2.5"], "Over 2.5")]
            if all(x):
                e["implied_goals"] = [round(v, 2) for v in implied_goals(*[k["prob"] for k in x])]
                sim = {k: float(v[0]) for k, v in football_markets(score_grid(*e["implied_goals"])).items()}
        for m, books in mk.items():
            for sel in {s for b in books for s in b["odds"]}:
                k = consensus(books, sel)
                cid = f"{match} | {m} | {sel}"
                if not k or not k["best"]:
                    continue
                ok = k["prob"] * k["best"] - 1 >= 0 and C["min_leg_odds"] <= k["best"] <= C["max_leg_odds"]
                if not ok and cid not in prev:
                    continue
                c = {"id": cid, "match": match, "competition": e["competition"], "kickoff_utc": e["kickoff_utc"], "market": m,
                     "selection": sel, "books": books, "screen_prob": round(k["prob"], 4), "screen_odds": k["best"],
                     "screen_ev": round(k["prob"] * k["best"] - 1, 4), "implied_goals": e.get("implied_goals"),
                     "sim_prob": None, "news_adjust": {}, "research": {}, "red_team": {}}
                if m.startswith("totals") and m != "totals 2.5":
                    c["sim_prob"] = sim.get(sel.lower().replace(" ", "_"))
                p = prev.get(cid, {})
                out.append({**c, **{f: p[f] for f in ("news_adjust", "research", "red_team") if p.get(f)}})
    seen = {c["id"] for c in out}                               # keep side markets that were added by hand
    return sorted(out, key=lambda c: -c["screen_ev"]) + [c for c in old if c["id"] not in seen]


def cmd_screen(a):
    f = day_file(a, "candidates.json")
    old = json.loads(f.read_text()) if f.exists() else []
    cs = screen(json.loads(day_file(a, "odds.json").read_text()), old)
    f.write_text(json.dumps(cs, indent=1))
    print(f"{len(cs)} candidates at or above fair value (research already done is kept)")
    for c in [c for c in cs if "screen_ev" in c][:a.top]:
        print(f"  {c['screen_ev'] * 100:+5.1f}%  {c['screen_prob'] * 100:4.1f}%  @{c['screen_odds']:<5}  {c['kickoff_utc'][5:16]}  {c['id']}")


def cmd_sim(a):
    if a.sport == "football":
        r = {"expected_goals": [a.home, a.away], **sim_football(a.home, a.away)}
    elif a.sport == "points":
        r = sim_points(a.home, a.away, a.sd_margin, a.sd_total, a.spread or [], a.total or [])
    else:
        r = sim_elo(a.home, a.away, best_of=a.best_of)
    print(json.dumps(r, indent=1))


def cmd_implied(a):
    h, d, w = devig([a.home, a.draw, a.away])
    lh, la = implied_goals(h, w, devig([a.over, a.under])[0])
    print(json.dumps({"fair": {"home": round(h, 4), "draw": round(d, 4), "away": round(w, 4)},
                      "expected_goals": [round(lh, 2), round(la, 2)], **sim_football(lh, la)}, indent=1))


def cmd_score(a):
    sc = [score_candidate(c) for c in json.loads(day_file(a, "candidates.json").read_text())]
    slips = make_slips(sc)
    day_file(a, "scored.json").write_text(json.dumps(sc, indent=1))
    day_file(a, "slips.json").write_text(json.dumps(slips, indent=1))
    print(f"candidates {len(sc)} | passed every gate {sum(c['passed'] for c in sc)} | slips {len(slips)} of {C['max_slips']}")
    for i, s in enumerate(slips, 1):
        print(f"\n#{i} {s['type']} @ {s['odds']} | win chance {s['prob'] * 100:.1f}% | value {s['ev'] * 100:+.1f}% | not below {s['min_odds_to_accept']}")
        for l in s["legs"]:
            print(f"   {l['match']} | {l['market']}: {l['selection']} @ {l['best_odds']} ({l['best_book']}) | {l['kickoff_utc']}")
    if slips:
        print(f"\nchance that all {len(slips)} win: {math.prod(s['prob'] for s in slips) * 100:.0f}%"
              f" | that none win: {math.prod(1 - s['prob'] for s in slips) * 100:.0f}%")
    print("\nrejected:")
    for c in [c for c in sc if not c["passed"]][:a.top]:
        print(f"   {c['id']}: {'; '.join(c['fails'])}")
    for c in sc:
        for x in c["flags"]:
            print(f"   CHECK {c['id']}: {x}")


def cmd_log(a):
    L = load_ledger()
    have = {s["slip_id"] for s in L}
    for i, s in enumerate(json.loads(day_file(a, "slips.json").read_text()), 1):
        if f"{a.date}-{i}" not in have:
            L.append({"slip_id": f"{a.date}-{i}", "logged_utc": iso(now()), **s, "result": None, "returned": None})
    LEDGER.write_text(json.dumps(L, indent=1))
    print("paper ledger entries:", len(L))


def cmd_open(a):
    for s in load_ledger():
        if s["result"] is None:
            print(s["slip_id"], "@", s["odds"], *[f"\n   {l['match']} | {l['market']}: {l['selection']} | {l['kickoff_utc']}" for l in s["legs"]])


def cmd_settle(a):
    L, res = load_ledger(), a.legs.split(",")
    s = next((s for s in L if s["slip_id"] == a.slip_id), None) or sys.exit("unknown slip id")
    if len(res) != len(s["legs"]) or set(res) - {"won", "lost", "void"}:
        sys.exit(f"give won, lost or void for each of the {len(s['legs'])} legs, separated by commas")
    closing = (a.closing_fair or "").split(",")
    for i, l in enumerate(s["legs"]):
        l["result"] = res[i]
        if i < len(closing) and closing[i]:
            l["closing_fair"] = float(closing[i])
    s["result"] = "lost" if "lost" in res else "won" if "won" in res else "void"
    s["returned"] = 0.0 if s["result"] == "lost" else round(math.prod(l["best_odds"] for l in s["legs"] if l["result"] == "won"), 3)
    LEDGER.write_text(json.dumps(L, indent=1))
    print(s["slip_id"], s["result"], "| returned", s["returned"], "paper units per 1")


def cmd_report(a):
    print(json.dumps(ledger_report(load_ledger()), indent=1))


def main():
    P = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    S = P.add_subparsers(dest="cmd", required=True)

    def add(name, text, date=False):
        q = S.add_parser(name, help=text)
        if date:
            q.add_argument("--date", default=now().strftime("%Y-%m-%d"), help="day folder, UTC date")
        return q
    add("doctor", "check that everything works")
    add("fetch", "download history for the backtest").add_argument("--seasons", type=int, default=8)
    q = add("odds", "live odds for the next 24 hours", True)
    q.add_argument("--list", action="store_true", help="only list competitions with matches (free)")
    q.add_argument("--only", help="key prefixes, e.g. soccer_epl,soccer_spain,basketball_nba")
    q.add_argument("--regions", default="eu")
    q.add_argument("--markets", default="h2h,totals")
    q.add_argument("--max-competitions", type=int, default=4)
    add("screen", "shortlist prices at or above fair value; rerun to refresh prices", True).add_argument("--top", type=int, default=40)
    q = add("implied", "football: turn 1X2 and over/under 2.5 odds into chances for every market")
    for x in ("home", "draw", "away", "over", "under"):
        q.add_argument(x, type=float)
    q = add("sim", "simulate from your own inputs")
    q.add_argument("sport", choices=["football", "points", "elo"])
    q.add_argument("home", type=float, help="expected goals, expected points, or rating")
    q.add_argument("away", type=float)
    q.add_argument("--sd-margin", type=float, default=12.5)
    q.add_argument("--sd-total", type=float, default=18.0)
    q.add_argument("--spread", type=float, nargs="*")
    q.add_argument("--total", type=float, nargs="*")
    q.add_argument("--best-of", type=int)
    add("score", "run every gate and build the slips", True).add_argument("--top", type=int, default=25)
    add("log", "save the slips to the paper ledger", True)
    add("open", "list unsettled slips")
    q = add("settle", "record a result")
    q.add_argument("slip_id")
    q.add_argument("--legs", required=True, help="won,lost,void for each leg")
    q.add_argument("--closing-fair", help="closing fair probability of each leg, if known")
    add("report", "hit rate, profit and whether it beats luck")
    a = P.parse_args()
    globals()["cmd_" + a.cmd](a)


if __name__ == "__main__":
    main()

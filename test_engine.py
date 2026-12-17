"""Run: python3 -m unittest -q test_engine"""
import json, tempfile, unittest
from argparse import Namespace
from datetime import timedelta
from pathlib import Path
from unittest import mock
import engine as e


def books(sel_odds, n=5, **kw):
    return [{"book": f"b{i}", "odds": dict(sel_odds), "seen_utc": e.iso(e.now() - timedelta(minutes=5)), **kw} for i in range(n)]


def cand(match="A v B", sel="A", best=2.0, **kw):
    b = books({"A": 1.8, "B": 2.1})
    b[0]["odds"][sel] = best
    base = {"id": match + sel, "match": match, "competition": "x", "kickoff_utc": e.iso(e.now() + timedelta(hours=5)), "market": "h2h",
            "selection": sel, "books": b, "research": {"sources": ["u1", "u2"], "team_news": "predicted"},
            "red_team": {"verdict": "survives"}}
    return {**base, **kw}


class Engine(unittest.TestCase):
    def test_devig(self):
        p = e.devig([1.85, 3.7, 4.4])
        self.assertAlmostEqual(sum(p), 1)
        self.assertTrue(all(a < 1 / o for a, o in zip(p, [1.85, 3.7, 4.4])))

    def test_implied_goals_round_trip(self):
        m = e.football_markets(e.score_grid(1.7, 1.1))
        h, a = e.implied_goals(*[float(m[k][0]) for k in ("home", "away", "over_2.5")])
        self.assertAlmostEqual(h, 1.7, delta=0.02)
        self.assertAlmostEqual(a, 1.1, delta=0.02)

    def test_gates(self):
        self.assertTrue(e.score_candidate(cand())["passed"], e.score_candidate(cand())["fails"])
        bad = {"late": cand(kickoff_utc=e.iso(e.now() + timedelta(hours=30))), "started": cand(kickoff_utc=e.iso(e.now() - timedelta(hours=1))),
               "sources": cand(research={"sources": ["u"], "team_news": "predicted"}), "news": cand(research={"sources": ["a", "b"]}),
               "red": cand(red_team={"verdict": "killed", "reason": "x"}), "no red": cand(red_team={}),
               "value": cand(best=1.8), "too good": cand(best=2.19), "sim": cand(sim_prob=0.45)}
        for k, c in bad.items():
            self.assertFalse(e.score_candidate(c)["passed"], k)

    def test_news_cannot_inflate(self):
        old = {"points": 0.2, "published_utc": e.iso(e.now() - timedelta(days=1)), "source": "u"}
        new = {"points": 0.2, "published_utc": e.iso(e.now()), "source": "u"}
        self.assertEqual(e.score_candidate(cand(news_adjust=old))["news_applied"], 0)
        self.assertEqual(e.score_candidate(cand(news_adjust=new))["news_applied"], e.C["max_news_up"])
        self.assertEqual(e.score_candidate(cand(news_adjust={"points": -0.05}))["news_applied"], -0.05)

    def test_slips(self):
        L = [dict(match=f"m{i}", selection="s", best_odds=o, final_prob=p, ev=p * o - 1, passed=True)
             for i, (o, p) in enumerate([(1.75, .59), (1.35, .75), (1.32, .77), (1.9, .55), (1.2, .84)])]
        S = e.make_slips(L + [{**L[0], "passed": False, "match": "bad"}])
        self.assertEqual(len(S), 3)
        used = [l["match"] for s in S for l in s["legs"]]
        self.assertEqual(len(used), len(set(used)))
        self.assertNotIn("bad", used)
        for s in S:
            self.assertGreaterEqual(s["odds"], 1.70)
            self.assertGreaterEqual(s["min_odds_to_accept"], 1.70)
        same = [{**L[1], "match": "m"}, {**L[2], "match": "m"}]
        self.assertEqual(e.make_slips(same), [])

    def test_full_day(self):
        ko = e.iso(e.now() + timedelta(hours=6))
        def book(k, h, d, a, o, u):
            return {"key": k, "markets": [{"key": "h2h", "last_update": e.iso(e.now()), "outcomes": [{"name": "Reds", "price": h}, {"name": "Draw", "price": d}, {"name": "Blues", "price": a}]},
                    {"key": "totals", "last_update": e.iso(e.now()), "outcomes": [{"name": "Over", "price": o, "point": 2.5}, {"name": "Under", "price": u, "point": 2.5}]}]}
        ev = {"id": "1", "sport_key": "soccer_x", "commence_time": ko, "home_team": "Reds", "away_team": "Blues",
              "bookmakers": [book("pinnacle", 1.80, 3.8, 4.8, 1.9, 1.98)] + [book(f"b{i}", 1.78, 3.7, 4.6, 1.87, 1.93) for i in range(4)] + [book("top", 1.90, 3.7, 4.5, 1.85, 1.93)]}
        def fake(url, *a, **k):
            body = [{"key": "soccer_x", "active": True, "has_outrights": False}] if url.endswith("/sports/") else [ev]
            return json.dumps(body).encode(), {"x-requests-remaining": "490"}
        with tempfile.TemporaryDirectory() as t, mock.patch.object(e, "http", fake), mock.patch.object(e, "DAYS", Path(t)), \
                mock.patch.object(e, "LEDGER", Path(t) / "ledger.json"), mock.patch("builtins.print"):
            a = Namespace(date="d", list=False, only=None, regions="eu", markets="h2h,totals", max_competitions=4, top=9)
            e.cmd_odds(a), e.cmd_screen(a)
            f = Path(t) / "d" / "candidates.json"
            cs = json.loads(f.read_text())
            self.assertEqual(cs[0]["selection"], "Reds")
            self.assertEqual(len(cs[0]["implied_goals"]), 2)
            cs[0].update(research={"sources": ["a", "b"], "team_news": "confirmed"}, red_team={"verdict": "survives"})
            f.write_text(json.dumps(cs + [cand("Reds v Blues", market="btts", selection="B", id="by hand", books=books({"A": 1.8, "B": 1.9}))]))
            e.cmd_odds(a), e.cmd_screen(a)                      # a price refresh must keep research and hand-added markets
            self.assertIn("by hand", [c["id"] for c in json.loads(f.read_text())])
            e.cmd_score(a), e.cmd_log(a), e.cmd_log(a)
            L = e.load_ledger()
            self.assertEqual(len(L), 1)
            e.cmd_settle(Namespace(slip_id="d-1", legs="won", closing_fair="0.55"))
            r = e.ledger_report(e.load_ledger())
            self.assertEqual((r["settled"], r["units"]), (1, 0.9))


if __name__ == "__main__":
    unittest.main()

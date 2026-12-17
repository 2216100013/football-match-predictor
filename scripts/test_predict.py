#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Small self-checks for the Dixon-Coles / correct-score additions (stdlib unittest)."""
import math
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import predict as P


class TestScoreMatrix(unittest.TestCase):
    def test_matrix_normalized(self):
        for rho in (0.0, -0.06, 0.04):
            p = P.score_matrix(1.5, 1.2, 10, rho)
            self.assertAlmostEqual(sum(sum(r) for r in p), 1.0, places=12)
            self.assertTrue(all(v >= 0 for r in p for v in r))

    def test_negative_rho_boosts_low_draws(self):
        p0 = P.score_matrix(1.5, 1.2, 10, 0.0)
        p1 = P.score_matrix(1.5, 1.2, 10, -0.05)
        self.assertGreater(p1[0][0], p0[0][0])
        self.assertGreater(p1[1][1], p0[1][1])
        self.assertLess(p1[1][0], p0[1][0])
        self.assertLess(p1[0][1], p0[0][1])

    def test_buckets_and_totals_sum_to_one(self):
        s = P.summarize(1.5, 1.2, 2.5, 10, -0.06)
        self.assertAlmostEqual(sum(s["score_buckets"].values()), 1.0, places=3)
        self.assertAlmostEqual(sum(s["result_probabilities"].values()), 1.0, places=3)
        ou = s["over_under"]
        self.assertAlmostEqual(ou["over"] + ou["under"] + ou["push"], 1.0, places=3)
        self.assertAlmostEqual(s["top3_share"], sum(t["probability"] for t in s["top_scores"][:3]), places=3)

    def test_invalid_rho_raises(self):
        with self.assertRaises(ValueError):
            P.summarize(4.0, 4.0, 2.5, 10, 0.2)


class TestCorrectScore(unittest.TestCase):
    def test_parse_and_devig(self):
        raw = {"1:0": 7.0, "0:0": 12.0, "2-1": 9.0, "junk": 5.0}
        cs = P.parse_cs_odds(raw, 1.4, 10)
        self.assertEqual(len(cs), 3)
        self.assertAlmostEqual(sum(q for _, _, q in cs), 1.0, places=12)
        self.assertEqual({(i, j) for i, j, _ in cs}, {(1, 0), (0, 0), (2, 1)})
        self.assertEqual(P.parse_cs_odds({}, 1.4, 10), [])

    def test_blend_normalized_and_preserves_unlisted(self):
        p = P.score_matrix(1.5, 1.2, 10, 0.0)
        cs = P.parse_cs_odds({"1:0": 7.0, "0:0": 12.0, "1:1": 6.5}, 1.4, 10)
        listed = {(a, b) for a, b, _ in cs}
        before = sum(p[i][j] for i in range(11) for j in range(11) if (i, j) not in listed)
        out = P.blend_cs(p, cs, 0.4)
        self.assertAlmostEqual(sum(sum(r) for r in out), 1.0, places=12)
        after = sum(out[i][j] for i in range(11) for j in range(11) if (i, j) not in listed)
        self.assertAlmostEqual(before, after, places=12)

    def test_calibrate_cs_recovers_synthetic_truth(self):
        xh, xa, rho = 1.6, 1.25, -0.06
        p = P.score_matrix(xh, xa, 10, rho)
        s = P.stats_from_matrix(p, xh, xa, 2.5, 10, rho)
        market = [s["result_probabilities"][k] for k in ("home_win", "draw", "away_win")]
        ou = s["over_under"]
        m_over = ou["over"] / (ou["over"] + ou["under"])
        cs = [(i, j, p[i][j]) for i in range(11) for j in range(11) if p[i][j] > 1e-7]
        out = P.calibrate_cs(1.45, 1.4, 2.5, 10, market, m_over, cs, cs_weight=0.25)
        self.assertAlmostEqual(out[0], xh, delta=0.1)
        self.assertAlmostEqual(out[1], xa, delta=0.1)
        self.assertAlmostEqual(out[2], rho, delta=0.03)


if __name__ == "__main__":
    unittest.main(verbosity=2)

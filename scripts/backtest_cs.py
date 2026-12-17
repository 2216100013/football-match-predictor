#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""正确比分校准回测（需要外部样例数据，不随 skill 分发）。

数据：football-charts.com 的免费样本 fc-odds-archive-sample-germany2-2024-25.zip
（2. Bundesliga 2024-25，306 场；本脚本用其中 bet365 FT 1X2 + O/U，bet365.us 正确比分）。
用法：
  python backtest_cs.py --data-dir path/to/fc-odds-archive-sample-germany2-2024-25

对比：
  旧版 = 独立泊松，对 1X2 去水 + 大小球主盘做 xG 网格校准；
  新版 = 旧版 xG 起点 + Dixon-Coles rho + 正确比分 KL 拟合 + CS log-pool（α=0.4）。
仅标准库。数据许可：evaluation and research only, 不随仓库再分发。
"""
import argparse
import csv
import math
import random
import sys
from collections import defaultdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import predict as P

MAX_GOALS = 10
CS_WEIGHT = 0.25
CS_BLEND = 0.4
CS_DEVIG_POWER = 1.4


def read_csv(path):
    with open(path, "r", encoding="utf-8-sig", newline="") as f:
        return list(csv.DictReader(f))


def load_dataset(data_dir):
    d = Path(data_dir)
    matches = {r["op_id"]: r for r in read_csv(d / "matches.csv") if r["ft_result"]}
    x12 = {}
    for r in read_csv(d / "odds_1x2.csv"):
        if r["scope"] == "ft" and r["bookmaker"] == "bet365":
            x12[r["op_id"]] = (float(r["close_home"]), float(r["close_draw"]), float(r["close_away"]))
    ou_main = {}
    for r in read_csv(d / "odds_ou.csv"):
        if r["scope"] != "ft" or r["bookmaker"] != "bet365":
            continue
        over, under = float(r["close_over"]), float(r["close_under"])
        p = (1.0 / over) / (1.0 / over + 1.0 / under)
        cand = (abs(p - 0.5), float(r["line"]), p)
        if r["op_id"] not in ou_main or cand < ou_main[r["op_id"]]:
            ou_main[r["op_id"]] = cand
    cs_rows = defaultdict(dict)
    for r in read_csv(d / "odds_cs.csv"):
        cs_rows[r["op_id"]][r["priced_score"]] = float(r["close_odds"])
    rows = []
    for op in matches:
        if op not in x12 or op not in ou_main or op not in cs_rows:
            continue
        m = matches[op]
        gh, ga = int(m["home_goals"]), int(m["away_goals"])
        odds = x12[op]
        inv = [1.0 / o for o in odds]
        s = sum(inv)
        market = [x / s for x in inv]
        _, line, m_over = ou_main[op]
        cs = P.parse_cs_odds(cs_rows[op], CS_DEVIG_POWER, MAX_GOALS)
        listed = {(i, j) for i, j, _ in cs}
        if (gh, ga) not in listed:
            continue
        rows.append({
            "op_id": op, "date": m["match_date"], "gh": gh, "ga": ga,
            "market": market, "line": line, "m_over": m_over, "cs": cs,
            "odds": odds,
        })
    rows.sort(key=lambda r: (r["date"], r["op_id"]))
    return rows


def outcome_probs(p):
    n = len(p)
    h = sum(p[i][j] for i in range(n) for j in range(i))
    d = sum(p[i][i] for i in range(n))
    a = sum(p[i][j] for i in range(n) for j in range(i + 1, n))
    return h, d, a


def top_scores(p, k=3):
    n = len(p)
    cells = sorted(((p[i][j], i, j) for i in range(n) for j in range(n)), reverse=True)
    return cells[:k]


def metrics(pp, gh_all, ga_all):
    """pp: list of matrices; gh_all/ga_all: actual scores."""
    S = len(pp)
    lls = []; top1 = 0; top3 = 0; pact = 0.0; bri = 0.0
    b1 = 0.0; rps = 0.0; acc = 0; ll1 = 0.0; bou = 0.0
    for p, gh, ga in zip(pp, gh_all, ga_all):
        lls.append(-math.log(max(p[gh][ga], 1e-15)))
        pact += p[gh][ga]
        order = sorted(((p[i][j], i, j) for i in range(len(p)) for j in range(len(p))), reverse=True)
        top1 += (order[0][1], order[0][2]) == (gh, ga)
        top3 += (gh, ga) in [(i, j) for _, i, j in order[:3]]
        bri += sum((p[i][j] - (1.0 if (i, j) == (gh, ga) else 0.0)) ** 2
                   for i in range(len(p)) for j in range(len(p)))
        h, d, a = outcome_probs(p)
        y = (1.0 if gh > ga else 0.0, 1.0 if gh == ga else 0.0, 1.0 if gh < ga else 0.0)
        b1 += (h - y[0]) ** 2 + (d - y[1]) ** 2 + (a - y[2]) ** 2
        cp = (h, h + d); cy = (y[0], y[0] + y[1])
        rps += ((cp[0] - cy[0]) ** 2 + (cp[1] - cy[1]) ** 2) / 2.0
        picked = max(range(3), key=lambda k: (h, d, a)[k])
        acc += picked == max(range(3), key=lambda k: y[k])
        ll1 += -math.log(max((h, d, a)[max(range(3), key=lambda k: y[k])], 1e-15))
        over = sum(p[i][j] for i in range(len(p)) for j in range(len(p)) if i + j >= 3)
        bou += (over - (1.0 if gh + ga >= 3 else 0.0)) ** 2
    return {
        "n": S, "ll": sum(lls) / S, "top1": top1 / S, "top3": top3 / S,
        "pactual": pact / S, "brier_cs": bri / S, "brier_1x2": b1 / S,
        "rps": rps / S, "acc": acc / S, "ll_1x2": ll1 / S, "brier_ou25": bou / S,
        "lls": lls,
    }


def boot_ci(d, n=5000, seed=42):
    rng = random.Random(seed)
    vals = []
    for _ in range(n):
        vals.append(sum(d[rng.randrange(len(d))] for _ in range(len(d))) / len(d))
    vals.sort()
    return vals[int(0.025 * n)], vals[int(0.975 * n)]


def main(argv=None):
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except Exception:
        pass
    ap = argparse.ArgumentParser()
    ap.add_argument("--data-dir", required=True)
    ap.add_argument("--span", type=float, default=1.2, help="旧版网格校准半宽（相对联赛均值先验）")
    args = ap.parse_args(argv)

    rows = load_dataset(args.data_dir)
    total_goals = sum(r["gh"] + r["ga"] for r in rows)
    avg = total_goals / len(rows)
    L = avg / 2.0
    prior_h, prior_a = 1.15 * L, 0.85 * L
    print(f"matches: {len(rows)} | league avg goals {avg:.3f} | prior xG {prior_h:.3f}/{prior_a:.3f}")

    P0, P1, P1b = [], [], []
    xs = []; zb = 0; bnd = 0
    for i, r in enumerate(rows):
        xh, xa, s0 = P.calibrate(prior_h, prior_a, r["line"], MAX_GOALS,
                                 r["market"], r["m_over"], args.span, 0.6, 0.0)
        if abs(xh - (prior_h - args.span)) < 1e-9 or abs(xh - (prior_h + args.span)) < 1e-9 or \
           abs(xa - (prior_a - args.span)) < 1e-9 or abs(xa - (prior_a + args.span)) < 1e-9:
            bnd += 1
        p0 = P.score_matrix(xh, xa, MAX_GOALS, 0.0)
        z = P.calibrate_cs(xh, xa, r["line"], MAX_GOALS, r["market"], r["m_over"], r["cs"],
                           CS_WEIGHT, None)
        xh1, xa1, rho = z
        p1 = P.score_matrix(xh1, xa1, MAX_GOALS, rho)
        pb = P.blend_cs(p1, r["cs"], CS_BLEND)
        P0.append(p0); P1.append(p1); P1b.append(pb)
        xs.append((xh, xa, xh1, xa1, rho))
    print(f"boundary hits in baseline grid: {bnd}; mean rho {sum(x[4] for x in xs)/len(xs):.4f}")

    gh = [r["gh"] for r in rows]; ga = [r["ga"] for r in rows]
    half = len(rows) // 2
    for tag, sl in [("all", slice(None)), ("first-half", slice(0, half)), ("second-half", slice(half, None))]:
        print(f"\n== {tag} (n={len(gh[sl])}) ==")
        for name, Pset in [("Poisson(1X2+OU)", P0), ("+DC+CS fit", P1), ("+CS log-pool", P1b)]:
            m = metrics(Pset[sl], gh[sl], ga[sl])
            print(f"  {name:16s} LL {m['ll']:.4f}  top1 {m['top1']:.3f}  top3 {m['top3']:.3f}  "
                  f"Pactual {m['pactual']:.4f}  BrierCS {m['brier_cs']:.4f}  "
                  f"Brier1X2 {m['brier_1x2']:.4f}  RPS {m['rps']:.4f}  acc {m['acc']:.3f}  "
                  f"LL1X2 {m['ll_1x2']:.4f}  BrierOU2.5 {m['brier_ou25']:.4f}")
    m0 = metrics(P0, gh, ga); m1 = metrics(P1b, gh, ga)
    d = [a - b for a, b in zip(m0["lls"], m1["lls"])]
    lo, hi = boot_ci(d)
    print(f"\npaired LL improvement (old-new): {sum(d)/len(d):.5f}  95% bootstrap CI [{lo:.5f}, {hi:.5f}]")
    for tag, sl in [("first-half", slice(0, half)), ("second-half", slice(half, None))]:
        dd = d[sl]; lo, hi = boot_ci(dd, seed=7)
        print(f"{tag}: {sum(dd)/len(dd):.5f}  CI [{lo:.5f}, {hi:.5f}]")


if __name__ == "__main__":
    main()

#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""泊松足球赛果计算器。

由双方预期进球（xG）推导胜平负、大小球、双方进球和最可能比分；
给出 1X2 欧赔时自动去水，并可用 --calibrate 做网格搜索校准 xG。

用法（PowerShell）：
  python predict.py --xg-home 1.45 --xg-away 1.10 --line 2.5
  python predict.py --xg-home 1.45 --xg-away 1.10 --line 2.5 `
      --odds-home 2.10 --odds-draw 3.30 --odds-away 3.60 `
      --ou-over 1.90 --ou-under 1.90 --calibrate

仅依赖标准库，输出 JSON。
"""
import argparse
import json
import math


def poisson_pmf(k: int, lam: float) -> float:
    return math.exp(-lam) * (lam ** k) / math.factorial(k)


def summarize(xg_home: float, xg_away: float, line: float, max_goals: int) -> dict:
    """返回完整概率摘要。"""
    ph = [poisson_pmf(i, xg_home) for i in range(max_goals + 1)]
    pa = [poisson_pmf(j, xg_away) for j in range(max_goals + 1)]

    home = draw = away = 0.0
    over = under = push = 0.0
    cells = []
    for i, pi in enumerate(ph):
        for j, pj in enumerate(pa):
            p = pi * pj
            cells.append((i, j, p))
            if i > j:
                home += p
            elif i == j:
                draw += p
            else:
                away += p
            total = i + j
            if total > line:
                over += p
            elif total < line:
                under += p
            else:
                push += p

    total_mass = sum(p for _, _, p in cells)
    # 截断到 max_goals 会有极小尾概率，按总质量归一，保证三项和为 1。
    home, draw, away = home / total_mass, draw / total_mass, away / total_mass
    over, under, push = over / total_mass, under / total_mass, push / total_mass

    btts = (1.0 - poisson_pmf(0, xg_home)) * (1.0 - poisson_pmf(0, xg_away))
    top = sorted(cells, key=lambda c: c[2], reverse=True)[:5]

    return {
        "xg_home": round(xg_home, 4),
        "xg_away": round(xg_away, 4),
        "expected_total_goals": round(xg_home + xg_away, 4),
        "line": line,
        "result_probabilities": {
            "home_win": round(home, 4),
            "draw": round(draw, 4),
            "away_win": round(away, 4),
        },
        "over_under": {
            "over": round(over, 4),
            "under": round(under, 4),
            "push": round(push, 4),
        },
        "both_teams_to_score": round(btts, 4),
        "top_scores": [
            {"score": f"{i}-{j}", "probability": round(p / total_mass, 4)}
            for i, j, p in top
        ],
    }


def devig(odds):
    """去掉博彩公司抽水，返回归一化后的隐含概率。"""
    inv = [1.0 / o for o in odds]
    s = sum(inv)
    return [x / s for x in inv]


def main():
    ap = argparse.ArgumentParser(description="Poisson football match predictor")
    ap.add_argument("--xg-home", type=float, required=True, help="主队初始 xG")
    ap.add_argument("--xg-away", type=float, required=True, help="客队初始 xG")
    ap.add_argument("--line", type=float, default=2.5, help="大小球盘口线（默认 2.5）")
    ap.add_argument("--max-goals", type=int, default=10, help="单侧最大进球数（默认 10）")
    ap.add_argument("--odds-home", type=float, help="主胜欧赔")
    ap.add_argument("--odds-draw", type=float, help="平局欧赔")
    ap.add_argument("--odds-away", type=float, help="客胜欧赔")
    ap.add_argument("--ou-over", type=float, help="大球赔率")
    ap.add_argument("--ou-under", type=float, help="小球赔率")
    ap.add_argument("--calibrate", action="store_true",
                    help="在初始 xG 基础上 ±0.4、步长 0.05 网格搜索，拟合市场隐含概率")
    ap.add_argument("--market-weight", type=float, default=0.6,
                    help="最终概率中市场隐含概率的权重（默认 0.6）")
    args = ap.parse_args()

    if args.xg_home <= 0 or args.xg_away <= 0:
        raise SystemExit("xG 必须为正数")

    base = summarize(args.xg_home, args.xg_away, args.line, args.max_goals)
    out = {
        "base": base,
        "market": None,
        "calibrated": None,
        "final_probabilities": None,
        "notes": [],
    }

    has_1x2 = all(v is not None for v in (args.odds_home, args.odds_draw, args.odds_away))
    if has_1x2:
        market = devig([args.odds_home, args.odds_draw, args.odds_away])
        market_dict = {
            "home_win": round(market[0], 4),
            "draw": round(market[1], 4),
            "away_win": round(market[2], 4),
            "source": "1X2 欧赔去水",
        }
        market_over = None
        if args.ou_over is not None and args.ou_under is not None:
            o_inv, u_inv = 1.0 / args.ou_over, 1.0 / args.ou_under
            market_over = o_inv / (o_inv + u_inv)
            market_dict["over"] = round(market_over, 4)
            market_dict["under"] = round(1.0 - market_over, 4)
            market_dict["line"] = args.line
        out["market"] = market_dict

        if args.calibrate:
            best = None  # (err, xh, xa, summary)
            for i in range(-8, 9):
                for j in range(-8, 9):
                    xh = max(0.2, args.xg_home + i * 0.05)
                    xa = max(0.2, args.xg_away + j * 0.05)
                    s = summarize(xh, xa, args.line, args.max_goals)
                    rp = s["result_probabilities"]
                    err = ((rp["home_win"] - market[0]) ** 2
                           + (rp["draw"] - market[1]) ** 2
                           + (rp["away_win"] - market[2]) ** 2)
                    if market_over is not None:
                        ou = s["over_under"]
                        denom = ou["over"] + ou["under"]
                        model_over = ou["over"] / denom if denom > 0 else 0.0
                        err += 0.5 * (model_over - market_over) ** 2
                    if best is None or err < best[0]:
                        best = (err, xh, xa, s)
            _, xh, xa, s = best
            model = s["result_probabilities"]
            w = args.market_weight
            final = {
                "home_win": round(w * market[0] + (1 - w) * model["home_win"], 4),
                "draw": round(w * market[1] + (1 - w) * model["draw"], 4),
                "away_win": round(w * market[2] + (1 - w) * model["away_win"], 4),
            }
            out["calibrated"] = {
                "xg_home": round(xh, 4),
                "xg_away": round(xa, 4),
                **{k: v for k, v in s.items() if k not in ("xg_home", "xg_away")},
            }
            out["final_probabilities"] = {
                "home_win": final["home_win"],
                "draw": final["draw"],
                "away_win": final["away_win"],
                "weights": {"market": w, "model": round(1 - w, 2)},
            }
        else:
            out["notes"].append("传了欧赔但没加 --calibrate：只输出去水市场概率，未校准模型")
    else:
        out["notes"].append("没有完整 1X2 欧赔：不使用市场校准，信心中等偏低")
    if not args.calibrate:
        out["final_probabilities"] = base["result_probabilities"]

    print(json.dumps(out, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()

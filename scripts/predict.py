#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""泊松足球赛果计算器（仅用标准库）。

三种用法：
  1) 直接给初始 xG：
     python predict.py --xg-home 1.45 --xg-away 1.10 --line 2.5 `
       --odds-home 2.10 --odds-draw 3.30 --odds-away 3.60 `
       --ou-over 1.90 --ou-under 1.90 --calibrate
  2) 从 JSON 配置读取（可用近 5-6 场进失球自动算初始 xG）：
     python predict.py --config match.json --format markdown
  3) 输出：--format json（默认）或 markdown（可直接贴进回答）。

配置 JSON（全部字段可选；CLI 参数优先于配置）：
{
  "league_avg_goals": 2.69,
  "recent": {
    "home": {"scored":  [0,1,2,2,0,1], "conceded": [1,2,4,2,4,2]},
    "away": {"scored":  [1,0,2,1,2],   "conceded": [0,0,1,1,1]}
  },
  "xg_home": 1.18, "xg_away": 1.46,
  "line": 3.0,
  "odds_home": 2.39, "odds_draw": 3.73, "odds_away": 2.90,
  "ou_over": 1.97, "ou_under": 1.92,
  "calibrate": true, "market_weight": 0.6, "calib_span": 0.4
}
recent.scored / recent.conceded 为「新 → 旧」顺序；若同时给了 xg_home/xg_away，直接使用，不再用近况计算。
"""
import argparse
import json
import math
import re
import sys

WEIGHTS = [0.8 ** i for i in range(6)]
CLAMP_LOW, CLAMP_HIGH = 0.6, 1.6


def poisson_pmf(k: int, lam: float) -> float:
    return math.exp(-lam) * (lam ** k) / math.factorial(k)


def score_matrix(xg_home, xg_away, max_goals=10, rho=0.0):
    """归一化的 0..max_goals 比分矩阵；rho!=0 时叠加 Dixon-Coles 低比分修正。"""
    ph = [poisson_pmf(i, xg_home) for i in range(max_goals + 1)]
    pa = [poisson_pmf(j, xg_away) for j in range(max_goals + 1)]
    p = [[ph[i] * pa[j] for j in range(max_goals + 1)] for i in range(max_goals + 1)]
    if rho:
        if max_goals < 1:
            return None
        # Dixon-Coles tau 只修正 0-0 / 1-0 / 0-1 / 1-1 四个低比分格
        tau = (1.0 - xg_home * xg_away * rho, 1.0 + xg_home * rho,
               1.0 + xg_away * rho, 1.0 - rho)
        if min(tau) <= 0:
            return None
        p[0][0] *= tau[0]
        p[1][0] *= tau[1]
        p[0][1] *= tau[2]
        p[1][1] *= tau[3]
    total = sum(sum(row) for row in p)
    return [[v / total for v in row] for row in p]


def stats_from_matrix(p, xg_home, xg_away, line, max_goals, rho=0.0):
    """从归一化比分矩阵计算胜平负、大小球、双方进球、Top 比分和比分桶。"""
    n = len(p)
    home = draw = away = over = under = push = btts = 0.0
    buckets = {"home_win_by_1": 0.0, "home_win_by_2plus": 0.0, "draw_0_0": 0.0,
               "draw_1_1": 0.0, "draw_other": 0.0, "away_win_by_1": 0.0,
               "away_win_by_2plus": 0.0}
    cells = []
    for i in range(n):
        for j in range(n):
            v = p[i][j]
            cells.append((i, j, v))
            if i > j:
                home += v
                buckets["home_win_by_1" if i - j == 1 else "home_win_by_2plus"] += v
            elif i == j:
                draw += v
                if i == 0:
                    buckets["draw_0_0"] += v
                elif i == 1:
                    buckets["draw_1_1"] += v
                else:
                    buckets["draw_other"] += v
            else:
                away += v
                buckets["away_win_by_1" if j - i == 1 else "away_win_by_2plus"] += v
            if i > 0 and j > 0:
                btts += v
            total = i + j
            if total > line:
                over += v
            elif total < line:
                under += v
            else:
                push += v
    top = sorted(cells, key=lambda c: c[2], reverse=True)[:5]
    return {
        "xg_home": round(xg_home, 4),
        "xg_away": round(xg_away, 4),
        "rho": round(rho, 4),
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
            {"score": f"{i}-{j}", "probability": round(v, 4)}
            for i, j, v in top
        ],
        "top3_share": round(sum(v for _, _, v in top[:3]), 4),
        "score_buckets": {k: round(v, 4) for k, v in buckets.items()},
    }


def summarize(xg_home: float, xg_away: float, line: float, max_goals: int, rho: float = 0.0) -> dict:
    """返回完整概率摘要。"""
    p = score_matrix(xg_home, xg_away, max_goals, rho)
    if p is None:
        raise ValueError("Dixon-Coles rho 与 xG 组合产生负概率")
    return stats_from_matrix(p, xg_home, xg_away, line, max_goals, rho)


_CS_SCORE_RE = re.compile(r"^\s*(\d+)\s*[:\-]\s*(\d+)\s*$")


def parse_cs_odds(raw, power=1.4, max_goals=10):
    """{"1:0": 7.5, ...} 十进制正确比分赔率 → 去水后的 (i, j, q) 列表。"""
    items = []
    for key, value in (raw or {}).items():
        m = _CS_SCORE_RE.match(str(key))
        if not m:
            continue
        try:
            odds = float(value)
        except (TypeError, ValueError):
            continue
        i, j = int(m.group(1)), int(m.group(2))
        if odds <= 1.0 or i > max_goals or j > max_goals:
            continue
        items.append((i, j, odds))
    if not items:
        return []
    # 正确比分盘抽水高、长尾多；归一化 power 去水（1.4 为大样本回测值）
    weights = [(i, j, (1.0 / o) ** power) for i, j, o in items]
    s = sum(w for _, _, w in weights)
    return [(i, j, w / s) for i, j, w in weights]


def cs_kl(p, cs):
    """模型在挂牌比分集合上的条件分布 → 市场去水分布的 KL。"""
    listed = sum(p[i][j] for i, j, _ in cs)
    if listed <= 0:
        return 1e9
    return sum(q * math.log(q / (p[i][j] / listed)) for i, j, q in cs if q > 0)


def blend_cs(p, cs, alpha):
    """在挂牌比分集合内做 log-pool，未挂牌比分的模型质量保持不变。"""
    if alpha <= 0 or not cs:
        return p
    listed = sum(p[i][j] for i, j, _ in cs)
    if listed <= 0:
        return p
    w = {(i, j): (p[i][j] ** (1.0 - alpha)) * (q ** alpha) for i, j, q in cs}
    s = sum(w.values())
    if s <= 0:
        return p
    out = [row[:] for row in p]
    for (i, j), v in w.items():
        out[i][j] = listed * v / s
    return out


def to_decimal(value):
    """接受十进制赔率（2.39 或 "2.39"）或美式赔率（"+130"/"-110"）。"""
    if value is None:
        return None
    if isinstance(value, (int, float)):
        return float(value)
    s = str(value).strip().upper().replace("EVEN", "+100")
    if s in ("", "OFF", "N/A", "NA", "-"):
        return None
    try:
        if s[0] in "+-":
            v = float(s)
            return round(1.0 + v / 100.0, 4) if v > 0 else round(1.0 + 100.0 / abs(v), 4)
        return float(s)
    except ValueError:
        return None


def devig(odds):
    inv = [1.0 / o for o in odds]
    s = sum(inv)
    return [x / s for x in inv]


def close_to(x):
    return max(CLAMP_LOW, min(CLAMP_HIGH, x))


def weighted_avg(values):
    vals = [float(v) for v in values][: len(WEIGHTS)]
    if not vals:
        raise ValueError("recent arrays are empty")
    w = WEIGHTS[: len(vals)]
    return sum(v * wi for v, wi in zip(vals, w)) / sum(w)


def compute_prior(league_avg_goals, home_recent, away_recent):
    """按技能第三步：时间衰减加权 → att/def → 主 1.15L / 客 0.85L 的初始 xG。"""
    if not league_avg_goals or league_avg_goals <= 0:
        raise ValueError("league_avg_goals must be positive")
    L = league_avg_goals / 2.0

    def team_side(recent):
        hs = weighted_avg(recent["scored"])
        ha = weighted_avg(recent["conceded"])
        return {
            "weighted_scored": round(hs, 3),
            "weighted_conceded": round(ha, 3),
            "att": round(close_to(hs / L), 3),
            "def": round(close_to(ha / L), 3),
            "games": len(recent["scored"]),
        }

    home = team_side(home_recent)
    away = team_side(away_recent)
    xg_home = 1.15 * L * home["att"] * away["def"]
    xg_away = 0.85 * L * away["att"] * home["def"]
    return {
        "method": "recent_goals_time_decay",
        "league_avg_goals": league_avg_goals,
        "L": round(L, 4),
        "home": home,
        "away": away,
        "xg_home": round(xg_home, 4),
        "xg_away": round(xg_away, 4),
    }


def calibrate(xg_home, xg_away, line, max_goals, market, market_over, span, weight, rho=0.0):
    """在初始 xG ±span、步长 0.05 网格搜索；返回 (xh, xa, summary)。"""
    n = max(1, int(round(span / 0.05)))
    best = None
    for i in range(-n, n + 1):
        for j in range(-n, n + 1):
            xh = max(0.2, xg_home + i * 0.05)
            xa = max(0.2, xg_away + j * 0.05)
            try:
                s = summarize(xh, xa, line, max_goals, rho)
            except ValueError:
                continue
            rp = s["result_probabilities"]
            err = (
                (rp["home_win"] - market[0]) ** 2
                + (rp["draw"] - market[1]) ** 2
                + (rp["away_win"] - market[2]) ** 2
            )
            if market_over is not None:
                ou = s["over_under"]
                denom = ou["over"] + ou["under"]
                model_over = ou["over"] / denom if denom > 0 else 0.0
                err += 0.5 * (model_over - market_over) ** 2
            if best is None or err < best[0]:
                best = (err, xh, xa, s)
    return best[1], best[2], best[3]


def _base_error(p, line, market, market_over):
    """独立于 summarize 舍入的 1X2 + OU 平方误差（用于 CS 校准目标）。"""
    n = len(p)
    home = draw = away = over = under = 0.0
    for i in range(n):
        for j in range(n):
            v = p[i][j]
            if i > j:
                home += v
            elif i == j:
                draw += v
            else:
                away += v
            if i + j > line:
                over += v
            elif i + j < line:
                under += v
    err = (home - market[0]) ** 2 + (draw - market[1]) ** 2 + (away - market[2]) ** 2
    if market_over is not None and over + under > 0:
        err += 0.5 * (over / (over + under) - market_over) ** 2
    return err


def _pattern_search(start, steps, fn, bounds, tol=0.002):
    """3 维模式搜索（坐标下降 + 步长减半）；不依赖 scipy。"""
    x = list(start)
    steps = list(steps)
    best = fn(x)
    while max(steps) > tol:
        improved = False
        for k in range(len(x)):
            for sign in (1.0, -1.0):
                y = x[:]
                y[k] += sign * steps[k]
                lo, hi = bounds[k]
                if not (lo <= y[k] <= hi):
                    continue
                v = fn(y)
                if v < best - 1e-12:
                    x, best = y, v
                    improved = True
                    break
        if not improved:
            steps = [s / 2.0 for s in steps]
    return x


def calibrate_cs(xg_home, xg_away, line, max_goals, market, market_over, cs,
                 cs_weight=0.25, fixed_rho=None):
    """从 1X2+OU 校准点出发，用正确比分赔率微调 xG，并拟合 Dixon-Coles rho。"""
    bounds = [(0.15, 5.0), (0.15, 5.0), (-0.2, 0.2)]

    def fn(z):
        r = fixed_rho if fixed_rho is not None else z[2]
        p = score_matrix(z[0], z[1], max_goals, r)
        if p is None:
            return 1e9
        return _base_error(p, line, market, market_over) + cs_weight * cs_kl(p, cs)

    best = None
    for r0 in ([fixed_rho] if fixed_rho is not None else [0.0, 0.08, -0.08]):
        z = _pattern_search([xg_home, xg_away, r0], [0.2, 0.2, 0.05], fn, bounds)
        v = fn(z)
        if best is None or v < best[0]:
            best = (v, z)
    z = best[1]
    r = fixed_rho if fixed_rho is not None else z[2]
    return round(z[0], 4), round(z[1], 4), round(r, 4)


def pct(x):
    return f"{x * 100:.1f}%"


def render_markdown(out, max_goals):
    base = out["base"]
    cal = out.get("calibrated")
    market = out.get("market")
    final = out["final_probabilities"]
    prior = out.get("prior")
    line = out["base"]["line"]
    lines = []

    if prior:
        ph, pa = prior["home"], prior["away"]
        lines.append(f"**初始 xG（近况加权先验）**：主 {base['xg_home']} / 客 {base['xg_away']}（合计 {base['expected_total_goals']}）")
        lines.append(
            f"- 联赛场均 {prior['league_avg_goals']} → L={prior['L']}；"
            f"主 att {ph['att']} def {ph['def']}（加权进 {ph['weighted_scored']} / 失 {ph['weighted_conceded']}，{ph['games']} 场）；"
            f"客 att {pa['att']} def {pa['def']}（加权进 {pa['weighted_scored']} / 失 {pa['weighted_conceded']}，{pa['games']} 场）"
        )
        lines.append("")
    elif out.get("notes"):
        pass

    lines.append("| 组成 | 主胜 | 平 | 客胜 | 说明 |")
    lines.append("|---|---|---|---|---|")
    rb = base["result_probabilities"]
    lines.append(f"| 初始模型 | {pct(rb['home_win'])} | {pct(rb['draw'])} | {pct(rb['away_win'])} | xG {base['xg_home']} / {base['xg_away']} |")
    if market:
        lines.append(
            f"| 市场去水 | {pct(market['home_win'])} | {pct(market['draw'])} | {pct(market['away_win'])} | "
            f"1X2 {out.get('_odds_raw', '')} |"
        )
    if cal:
        rc = cal["result_probabilities"]
        lines.append(
            f"| 校准模型 | {pct(rc['home_win'])} | {pct(rc['draw'])} | {pct(rc['away_win'])} | "
            f"xG {cal['xg_home']} / {cal['xg_away']}（合计 {cal['expected_total_goals']}，rho {cal.get('rho', 0)}） |"
        )
    w = final.get("weights", {}).get("market")
    label = f"**最终（市场 {int(round(w * 100))}% + 模型 {int(round((1 - w) * 100))}%）**" if w is not None else "**最终**"
    lines.append(f"| {label} | **{pct(final['home_win'])}** | **{pct(final['draw'])}** | **{pct(final['away_win'])}** | |")
    lines.append("")

    p = out["_final_p"]
    fh = cal["xg_home"] if cal else base["xg_home"]
    fa = cal["xg_away"] if cal else base["xg_away"]
    frho = cal.get("rho", 0.0) if cal else 0.0

    # 大小球：给定盘口线 + 2.5 参考（均来自最终比分矩阵，含 CS log-pool）
    def ou_text(line_value):
        ou = stats_from_matrix(p, fh, fa, line_value, max_goals, frho)["over_under"]
        if float(line_value).is_integer():
            return f"{line_value} 线 大 {pct(ou['over'])} / 走 {pct(ou['push'])} / 小 {pct(ou['under'])}"
        return f"{line_value} 线 大 {pct(ou['over'])} / 小 {pct(ou['under'])}"

    ou_parts = [ou_text(line)]
    if abs(line - 2.5) > 1e-9:
        ou_parts.append(ou_text(2.5))
    lines.append("**大小球（基于最终比分矩阵）**：" + "；".join(ou_parts))

    s_final = stats_from_matrix(p, fh, fa, line, max_goals, frho)
    lines.append(f"**双方进球**：{pct(s_final['both_teams_to_score'])}")
    top = s_final["top_scores"][:3]
    lines.append("**Top 3 比分**：" + " > ".join(f"{t['score']} ({pct(t['probability'])})" for t in top)
                 + f"（前三合计 {pct(s_final['top3_share'])}）")
    b = s_final["score_buckets"]
    bucket_names = [("home_win_by_1", "主胜1球"), ("home_win_by_2plus", "主胜2+球"),
                    ("draw_0_0", "0-0"), ("draw_1_1", "1-1"), ("draw_other", "其他平局"),
                    ("away_win_by_1", "客胜1球"), ("away_win_by_2plus", "客胜2+球")]
    lines.append("**比分桶**：" + "；".join(f"{name} {pct(b[key])}" for key, name in bucket_names))
    cs_info = out.get("correct_score")
    if cs_info:
        lines.append(
            f"**正确比分校准**：挂牌 {cs_info['n_listed']} 个比分，power 去水 {cs_info['devig_power']}，"
            f"CS 权重 {cs_info['cs_weight']}，log-pool α {cs_info['cs_blend']}，rho "
            + ("拟合" if cs_info["rho_fitted"] else "固定")
        )
    if out.get("notes"):
        lines.append("")
        lines.append("备注：" + "；".join(out["notes"]))
    return "\n".join(lines)


def main(argv=None):
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except Exception:
        pass

    ap = argparse.ArgumentParser(description="Poisson football match predictor")
    ap.add_argument("--config", help="JSON 配置文件路径")
    ap.add_argument("--xg-home", type=float, help="主队初始 xG")
    ap.add_argument("--xg-away", type=float, help="客队初始 xG")
    ap.add_argument("--line", type=float, help="大小球盘口线（默认 2.5）")
    ap.add_argument("--max-goals", type=int, help="单侧最大进球数（默认 10）")
    ap.add_argument("--odds-home", help="主胜欧赔（十进制或 +130）")
    ap.add_argument("--odds-draw", help="平局欧赔")
    ap.add_argument("--odds-away", help="客胜欧赔")
    ap.add_argument("--ou-over", help="大球赔率")
    ap.add_argument("--ou-under", help="小球赔率")
    ap.add_argument("--calibrate", action="store_true", default=None, help="网格搜索校准 xG")
    ap.add_argument("--market-weight", type=float, help="最终概率中市场隐含概率的权重（默认 0.6）")
    ap.add_argument("--calib-span", type=float, help="校准网格半宽（默认 0.4）")
    ap.add_argument("--rho", type=float, help="Dixon-Coles rho；省略且给了正确比分赔率时自动拟合")
    ap.add_argument("--cs-weight", type=float, help="正确比分 KL 项权重（默认 0.25）")
    ap.add_argument("--cs-blend", type=float, help="最终比分矩阵与正确比分市场的 log-pool 权重（默认 0.4）")
    ap.add_argument("--cs-devig-power", type=float, help="正确比分赔率的归一化 power 去水指数（默认 1.4）")
    ap.add_argument("--format", choices=("json", "markdown"), help="输出格式（默认 json）")
    args = ap.parse_args(argv)

    cfg = {}
    if args.config:
        with open(args.config, "r", encoding="utf-8") as f:
            cfg = json.load(f)

    def pick(cli_value, key, default=None):
        if cli_value is not None:
            return cli_value
        return cfg.get(key, default)

    line = pick(args.line, "line", 2.5)
    max_goals = pick(args.max_goals, "max_goals", 10)
    weight = pick(args.market_weight, "market_weight", 0.6)
    calibrate_flag = pick(args.calibrate, "calibrate", False)
    fmt = pick(args.format, "format", "json")
    span = pick(args.calib_span, "calib_span", 0.4)
    rho_cfg = pick(args.rho, "rho", None)
    rho_fixed = None if rho_cfg is None else float(rho_cfg)
    cs_weight = float(pick(args.cs_weight, "cs_weight", 0.25))
    cs_blend = float(pick(args.cs_blend, "cs_blend", 0.4))
    cs_devig_power = float(pick(args.cs_devig_power, "cs_devig_power", 1.4))
    if not 0.0 <= cs_blend <= 1.0:
        raise SystemExit("cs_blend 必须在 0..1 之间")
    cs = parse_cs_odds(cfg.get("correct_score_odds"), cs_devig_power, max_goals)

    odds_home = to_decimal(pick(args.odds_home, "odds_home"))
    odds_draw = to_decimal(pick(args.odds_draw, "odds_draw"))
    odds_away = to_decimal(pick(args.odds_away, "odds_away"))
    ou_over = to_decimal(pick(args.ou_over, "ou_over"))
    ou_under = to_decimal(pick(args.ou_under, "ou_under"))

    xg_home = pick(args.xg_home, "xg_home")
    xg_away = pick(args.xg_away, "xg_away")
    prior = None
    if xg_home is None or xg_away is None:
        recent = cfg.get("recent") or {}
        league_avg = cfg.get("league_avg_goals")
        if league_avg and recent.get("home") and recent.get("away"):
            prior = compute_prior(float(league_avg), recent["home"], recent["away"])
            xg_home, xg_away = prior["xg_home"], prior["xg_away"]
        else:
            raise SystemExit(
                "缺少初始 xG：请传 --xg-home/--xg-away，或在 config 里给 xg_home/xg_away，"
                "或给 league_avg_goals + recent.home/away 的 scored/conceded（新→旧）。"
            )
    if xg_home <= 0 or xg_away <= 0:
        raise SystemExit("xG 必须为正数")

    base = summarize(xg_home, xg_away, line, max_goals, rho_fixed or 0.0)
    out = {
        "prior": prior,
        "base": base,
        "market": None,
        "calibrated": None,
        "final_probabilities": None,
        "correct_score": None,
        "notes": [],
    }

    has_1x2 = all(v is not None for v in (odds_home, odds_draw, odds_away))
    if has_1x2:
        market = devig([odds_home, odds_draw, odds_away])
        market_dict = {
            "home_win": round(market[0], 4),
            "draw": round(market[1], 4),
            "away_win": round(market[2], 4),
            "source": "1X2 欧赔去水",
            "odds": {"home": odds_home, "draw": odds_draw, "away": odds_away},
        }
        market_over = None
        if ou_over is not None and ou_under is not None:
            o_inv, u_inv = 1.0 / ou_over, 1.0 / ou_under
            market_over = o_inv / (o_inv + u_inv)
            market_dict["over"] = round(market_over, 4)
            market_dict["under"] = round(1.0 - market_over, 4)
            market_dict["line"] = line
            market_dict["ou_odds"] = {"over": ou_over, "under": ou_under}
        out["market"] = market_dict

        if calibrate_flag:
            rho = rho_fixed if rho_fixed is not None else 0.0
            xh, xa, s = calibrate(xg_home, xg_away, line, max_goals, market, market_over, span, weight, rho)
            if cs:
                xh, xa, rho = calibrate_cs(xh, xa, line, max_goals, market, market_over, cs,
                                           cs_weight=cs_weight, fixed_rho=rho_fixed)
                p = score_matrix(xh, xa, max_goals, rho)
                p = blend_cs(p, cs, cs_blend)
                s = stats_from_matrix(p, xh, xa, line, max_goals, rho)
                out["_final_p"] = p
                out["correct_score"] = {
                    "n_listed": len(cs),
                    "devig_power": cs_devig_power,
                    "cs_weight": cs_weight,
                    "cs_blend": cs_blend,
                    "rho_fitted": rho_fixed is None,
                    "rho": rho,
                }
            else:
                out["_final_p"] = score_matrix(round(xh, 4), round(xa, 4), max_goals, rho)
            model = s["result_probabilities"]
            final = {
                "home_win": round(weight * market[0] + (1 - weight) * model["home_win"], 4),
                "draw": round(weight * market[1] + (1 - weight) * model["draw"], 4),
                "away_win": round(weight * market[2] + (1 - weight) * model["away_win"], 4),
            }
            out["calibrated"] = s
            out["final_probabilities"] = {
                "home_win": final["home_win"],
                "draw": final["draw"],
                "away_win": final["away_win"],
                "weights": {"market": weight, "model": round(1 - weight, 2)},
            }
        else:
            out["notes"].append("传了欧赔但没加 --calibrate：只输出去水市场概率，未校准模型")
            if cs:
                out["notes"].append("给了 correct_score_odds 但未加 --calibrate：未做 CS 校准")
    else:
        out["notes"].append("没有完整 1X2 欧赔：不使用市场校准，模型单独给出概率")
        if calibrate_flag:
            out["notes"].append("--calibrate 需要 1X2 欧赔，已忽略校准")
    if out["final_probabilities"] is None:
        out["final_probabilities"] = base["result_probabilities"]

    if "_final_p" not in out:
        cal = out.get("calibrated")
        if cal:
            out["_final_p"] = score_matrix(cal["xg_home"], cal["xg_away"], max_goals, cal.get("rho", 0.0))
        else:
            out["_final_p"] = score_matrix(xg_home, xg_away, max_goals, rho_fixed or 0.0)

    if out.get("calibrated"):
        out["_odds_raw"] = f"{odds_home}/{odds_draw}/{odds_away}"
    else:
        out["_odds_raw"] = ""

    if fmt == "markdown":
        print(render_markdown(out, max_goals))
    else:
        out.pop("_odds_raw", None)
        out.pop("_final_p", None)
        print(json.dumps(out, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()

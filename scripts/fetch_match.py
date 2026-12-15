#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""ESPN 公开接口速取足球数据（仅用标准库，无需 API key）。

三种模式：
  1) 某天赛程 / 某场赔率与近况（默认）：
     python fetch_match.py --league 澳超 --date 2026-12-15 --home Adelaide --away Brisbane
  2) 联赛积分榜 + 联赛场均进球：
     python fetch_match.py --league aus.1 --standings
  3) 某队最近 N 场比分（用于时间衰减加权）：
     python fetch_match.py --league aus.1 --team 5321 --last 6

说明：
  - 数据源为 ESPN 公开 JSON 接口（site.api.espn.com），非博彩公司官方口。
  - 赔率来自 ESPN 展示的 DraftKings 盘口（1X2 / 大小球 / 让球，含开盘/收盘/当前），
    只作市场参考；缺失时字段为 null，不会瞎补。
  - 时间输出 UTC 与北京时间（UTC+8）；当地开球时间以联赛/俱乐部官方为准。
"""
import argparse
import json
import re
import sys
import urllib.error
import urllib.request
from datetime import datetime, timedelta, timezone

BASE = "https://site.api.espn.com/apis/site/v2/sports/soccer"
TIMEOUT = 25

LEAGUE_ALIASES = {
    "澳超": "aus.1", "澳甲": "aus.1", "a-league": "aus.1", "a league": "aus.1",
    "英超": "eng.1", "英冠": "eng.2",
    "西甲": "esp.1", "意甲": "ita.1", "德甲": "ger.1", "德乙": "ger.2", "法甲": "fra.1",
    "欧冠": "uefa.champions", "欧联": "uefa.europa", "欧协联": "uefa.europa.conf",
    "中超": "chn.1", "日职": "jpn.1", "日乙": "jpn.2", "韩K": "kor.1",
    "美职": "usa.1", "美职联": "usa.1", "沙超": "ksa.1", "荷甲": "ned.1", "葡超": "por.1",
    "苏超": "sco.1", "比甲": "bel.1", "土超": "tur.1", "希腊超": "gre.1",
    "瑞士超": "sui.1", "奥甲": "aut.1", "亚冠": "afc.champions",
}


def norm_league(value):
    v = (value or "").strip()
    return LEAGUE_ALIASES.get(v.lower(), LEAGUE_ALIASES.get(v, v))


def http_json(url):
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    with urllib.request.urlopen(req, timeout=TIMEOUT) as resp:
        return json.load(resp)


def parse_american(value):
    """ESPN 赔率转十进制；'OFF'/空/非数字 → None。"""
    if value is None:
        return None
    if isinstance(value, (int, float)):
        return float(value)
    s = str(value).strip().upper().replace("EVEN", "+100")
    if s in ("", "OFF", "N/A", "NA", "-"):
        return None
    try:
        v = float(s)
    except ValueError:
        return None
    if s.startswith("+") or v > 0:
        return round(1.0 + v / 100.0, 4) if v > 0 else None
    if v < 0:
        return round(1.0 + 100.0 / abs(v), 4)
    return None


def parse_line(value):
    if value is None:
        return None
    s = str(value).strip().lower()
    m = re.search(r"-?\d+(?:\.\d+)?", s)
    return float(m.group(0)) if m else None


def to_num(value):
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def fmt_time(iso):
    if not iso:
        return "", ""
    try:
        dt = datetime.fromisoformat(iso.replace("Z", "+00:00"))
    except ValueError:
        return iso, ""
    bj = dt.astimezone(timezone(timedelta(hours=8)))
    return dt.strftime("%Y-%m-%d %H:%M UTC"), bj.strftime("%Y-%m-%d %H:%M 北京时间")


def side_name(t):
    return t.get("displayName") or t.get("name") or t.get("shortDisplayName") or "?"


def score_of(comp):
    sc = comp.get("score")
    if isinstance(sc, dict):
        return sc.get("displayValue") or sc.get("value")
    return sc


def odds_side(ml):
    """返回 {open, close, current, best(十进制), best_source}。"""
    out = {}
    if not isinstance(ml, dict):
        return out
    for k in ("open", "close", "current"):
        v = ml.get(k)
        if isinstance(v, dict):
            out[k] = v.get("odds")
    for k in ("current", "close", "open"):
        dec = parse_american(out.get(k))
        if dec is not None:
            out["best"] = dec
            out["best_source"] = k
            break
    return out


def extract_odds(competition):
    odds_list = competition.get("odds") or []
    if not odds_list:
        return None
    o = odds_list[0] or {}
    ml = o.get("moneyline") or {}
    home = odds_side(ml.get("home"))
    draw = odds_side(ml.get("draw"))
    away = odds_side(ml.get("away"))
    novig = None
    novig_source = None
    for tier in ("current", "close", "open"):
        trio = [parse_american(x.get(tier)) for x in (home, draw, away)]
        if all(v is not None for v in trio):
            inv = [1.0 / v for v in trio]
            s = sum(inv)
            novig = {"home": round(inv[0] / s, 4), "draw": round(inv[1] / s, 4),
                     "away": round(inv[2] / s, 4)}
            novig_source = tier
            break

    total = o.get("total") or {}

    def ou_side(d):
        res = {}
        if not isinstance(d, dict):
            return res
        for k in ("open", "close", "current"):
            v = d.get(k)
            if isinstance(v, dict):
                res[k] = {"line": parse_line(v.get("line")), "odds": v.get("odds")}
        return res

    over = ou_side(total.get("over"))
    under = ou_side(total.get("under"))
    spread = o.get("pointSpread") or {}

    return {
        "provider": (o.get("provider") or {}).get("name"),
        "details": o.get("details"),
        "moneyline": {"home": home, "draw": draw, "away": away,
                      "novig": novig, "novig_source": novig_source},
        "total": {
            "line": o.get("overUnder"),
            "over": over,
            "under": under,
        },
        "spread": {
            "home": (spread.get("home") or {}).get("current"),
            "away": (spread.get("away") or {}).get("current"),
        },
    }


def event_record(ev):
    c = (ev.get("competitions") or [{}])[0]
    comps = {x.get("homeAway"): x for x in (c.get("competitors") or [])}
    home = comps.get("home", {})
    away = comps.get("away", {})
    st = (c.get("status") or {}).get("type") or {}
    utc, bj = fmt_time(ev.get("date") or c.get("date"))
    season = ev.get("season") or {}
    return {
        "id": ev.get("id"),
        "league": (ev.get("league") or {}).get("abbreviation") or (ev.get("league") or {}).get("name"),
        "date_utc": utc,
        "date_beijing": bj,
        "status": {
            "state": st.get("state"),
            "detail": st.get("shortDetail") or st.get("detail"),
            "description": st.get("description"),
        },
        "venue": (c.get("venue") or {}).get("fullName") or (ev.get("venue") or {}).get("displayName"),
        "season_type": (season.get("type") or {}).get("name") if isinstance(season.get("type"), dict) else season.get("slug"),
        "home": {
            "id": (home.get("team") or {}).get("id"),
            "name": side_name(home.get("team") or {}),
            "abbr": (home.get("team") or {}).get("abbreviation"),
            "score": score_of(home),
            "form": home.get("form"),
            "record": (home.get("records") or [{}])[0].get("summary"),
        },
        "away": {
            "id": (away.get("team") or {}).get("id"),
            "name": side_name(away.get("team") or {}),
            "abbr": (away.get("team") or {}).get("abbreviation"),
            "score": score_of(away),
            "form": away.get("form"),
            "record": (away.get("records") or [{}])[0].get("summary"),
        },
        "odds": extract_odds(c),
        "link": f"https://www.espn.com/soccer/match/_/gameId/{ev.get('id')}",
    }


def matches_filter(rec, home_q, away_q):
    def in_team(q, team):
        if not q:
            return True
        q = q.strip().lower()
        hay = " ".join(str(team.get(k) or "") for k in ("name", "abbr", "id")).lower()
        return q in hay

    return in_team(home_q, rec["home"]) and in_team(away_q, rec["away"])


def text_event(rec):
    lines = []
    lines.append(f"比赛: {rec['home']['name']} vs {rec['away']['name']}  (event {rec['id']})")
    lines.append(f"时间: {rec['date_utc']} / {rec['date_beijing']}")
    st = rec["status"]
    lines.append(f"状态: {st['state']} ({st['detail']} / {st['description']})")
    if rec.get("venue"):
        lines.append(f"场地: {rec['venue']}")
    if rec.get("season_type"):
        lines.append(f"阶段: {rec['season_type']}")
    lines.append(
        f"主队: {rec['home']['name']} [{rec['home']['abbr']}] id={rec['home']['id']} "
        f"score={rec['home']['score']} form={rec['home']['form']} 战绩={rec['home']['record']} (W-D-L)"
    )
    lines.append(
        f"客队: {rec['away']['name']} [{rec['away']['abbr']}] id={rec['away']['id']} "
        f"score={rec['away']['score']} form={rec['away']['form']} 战绩={rec['away']['record']} (W-D-L)"
    )
    odds = rec.get("odds")
    if not odds:
        lines.append("赔率: 无")
    else:
        ml = odds["moneyline"]

        def fmt_side(d):
            if not d:
                return "无"
            raw = d.get("current") or d.get("close") or d.get("open")
            dec = d.get("best")
            src = d.get("best_source")
            return f"{raw}({dec}, {src})" if dec else f"{raw}"

        lines.append(f"赔率 ({odds.get('provider')}): 主 {fmt_side(ml['home'])} | 平 {fmt_side(ml['draw'])} | 客 {fmt_side(ml['away'])}")
        if ml.get("novig"):
            nv = ml["novig"]
            lines.append(
                f"  去水 1X2: 主 {nv['home']*100:.1f}% / 平 {nv['draw']*100:.1f}% / 客 {nv['away']*100:.1f}% "
                f"({ml.get('novig_source')})"
            )
        t = odds.get("total") or {}

        def tier_val(s, tier, key):
            if not s:
                return None
            v = s.get(tier)
            return v.get(key) if isinstance(v, dict) else None

        over, under = t.get("over") or {}, t.get("under") or {}
        cur_line = tier_val(over, "current", "line") or tier_val(under, "current", "line")
        cur_over = tier_val(over, "current", "odds")
        cur_under = tier_val(under, "current", "odds")
        open_line = tier_val(over, "open", "line")
        close_line = tier_val(over, "close", "line")
        if cur_line is not None:
            lines.append(
                f"  大小球: 当前线 {cur_line} | 大 {cur_over} / 小 {cur_under}"
                f"（开盘线 {open_line}，收盘线 {close_line}；ESPN overUnder={t.get('line')}）"
            )
        else:
            lines.append(
                f"  大小球: 无当前盘口（开盘线 {open_line}，收盘线 {close_line}；ESPN overUnder={t.get('line')}）"
            )
        sp = odds.get("spread") or {}
        hs, as_ = sp.get("home"), sp.get("away")
        if hs or as_:
            lines.append(f"  让球: 主 {hs.get('line') if hs else '?'} @ {hs.get('odds') if hs else '?'} | 客 {as_.get('line') if as_ else '?'} @ {as_.get('odds') if as_ else '?'}")
    if rec.get("link"):
        lines.append(f"来源: {rec['link']}")
    return "\n".join(lines)


def cmd_scoreboard(args):
    league = norm_league(args.league)
    date = args.date or datetime.now(timezone(timedelta(hours=8))).strftime("%Y-%m-%d")
    ymd = date.replace("-", "")
    url = f"{BASE}/{league}/scoreboard?dates={ymd}"
    data = http_json(url)
    events = data.get("events") or []
    recs = [event_record(ev) for ev in events]
    for rec in recs:
        rec["league"] = league
    if args.home or args.away:
        recs = [r for r in recs if matches_filter(r, args.home, args.away)]
    if args.format == "json":
        print(json.dumps({"league": league, "date": date, "events": recs}, ensure_ascii=False, indent=2))
        return 0
    if not recs:
        print(f"没有找到比赛（league={league}, date={date}, home={args.home}, away={args.away}）。")
        print("提示: 可先用 --standings 或去掉 --home/--away 看当天全部赛程；日期按 UTC 日。")
        return 1
    multi = len(recs) > 1 and not (args.home or args.away)
    for i, rec in enumerate(recs):
        if i:
            print("-" * 60)
        if multi:
            print(
                f"[{i}] {rec['date_beijing']} | {rec['home']['name']} vs {rec['away']['name']} | "
                f"{rec['status']['state']} {rec['status']['detail']} | event {rec['id']}"
            )
        else:
            print(text_event(rec))
    return 0


def stat_value(entry, name):
    for s in entry.get("stats", []):
        if s.get("name") == name:
            return s.get("value")
    return None


def cmd_standings(args):
    league = norm_league(args.league)
    url = f"https://site.api.espn.com/apis/v2/sports/soccer/{league}/standings"
    data = http_json(url)
    children = data.get("children") or []
    entries = []
    if children:
        entries = ((children[0].get("standings") or {}).get("entries")) or []
    if not entries:
        print(f"没有拿到 {league} 的积分榜。")
        return 1
    rows = []
    for e in entries:
        team = e.get("team") or {}
        rows.append(
            {
                "rank": stat_value(e, "rank"),
                "team": team.get("displayName") or team.get("name"),
                "gp": stat_value(e, "gamesPlayed"),
                "w": stat_value(e, "wins"),
                "d": stat_value(e, "ties"),
                "l": stat_value(e, "losses"),
                "gf": stat_value(e, "pointsFor"),
                "ga": stat_value(e, "pointsAgainst"),
                "gd": stat_value(e, "pointDifferential"),
                "pts": stat_value(e, "points"),
            }
        )
    rows.sort(key=lambda r: (r["rank"] is None, r["rank"]))

    def n(v):
        try:
            return float(v)
        except (TypeError, ValueError):
            return 0.0

    total_gf = sum(n(r["gf"]) for r in rows)
    total_gp = sum(n(r["gp"]) for r in rows)
    avg = (2.0 * total_gf / total_gp) if total_gp else None
    out = {
        "league": league,
        "league_avg_goals_per_match": round(avg, 3) if avg else None,
        "table": [
            {k: (int(v) if isinstance(v, float) and v.is_integer() else v) for k, v in r.items()}
            for r in rows
        ],
    }
    if args.format == "json":
        print(json.dumps(out, ensure_ascii=False, indent=2))
        return 0
    print(f"联赛: {league} | 联赛场均总进球: {out['league_avg_goals_per_match']}")
    print(f"{'#':>3} {'球队':<28}{'场':>3}{'胜':>3}{'平':>3}{'负':>3}{'进':>4}{'失':>4}{'净':>4}{'分':>4}")
    for r in out["table"]:
        print(
            f"{str(r['rank']):>3} {str(r['team']):<28}{str(r['gp']):>3}{str(r['w']):>3}{str(r['d']):>3}"
            f"{str(r['l']):>3}{str(r['gf']):>4}{str(r['ga']):>4}{str(r['gd']):>4}{str(r['pts']):>4}"
        )
    return 0


def list_teams(league):
    data = http_json(f"{BASE}/{league}/teams")
    teams = []
    for sport in data.get("sports", []):
        for lg in sport.get("leagues", []):
            for t in lg.get("teams", []):
                tm = t.get("team") or t
                teams.append({"id": str(tm.get("id")), "name": tm.get("displayName") or tm.get("name"),
                              "abbr": tm.get("abbreviation")})
    return teams


def resolve_team(league, query):
    q = str(query).strip()
    if q.isdigit():
        return q, None
    teams = list_teams(league)
    ql = q.lower()
    hits = [t for t in teams if ql in (t["name"] or "").lower() or ql == (t["abbr"] or "").lower()]
    if not hits:
        hits = [t for t in teams if ql in str(t["abbr"] or "").lower()]
    if len(hits) == 1:
        return hits[0]["id"], hits[0]["name"]
    if not hits:
        raise SystemExit(f"找不到球队 {query}；可用的有: " + ", ".join(f"{t['id']}:{t['name']}" for t in teams[:40]))
    raise SystemExit("匹配到多支球队: " + ", ".join(f"{t['id']}:{t['name']}" for t in hits) + "；请直接传 team id")


def cmd_team(args):
    league = norm_league(args.league)
    team_id, team_name = resolve_team(league, args.team)
    url = f"{BASE}/{league}/teams/{team_id}/schedule"
    data = http_json(url)
    team = data.get("team") or {}
    display = (team.get("displayName") or team.get("name") or team_name or team_id)
    events = data.get("events") or []
    matches = []
    for ev in events:
        c = (ev.get("competitions") or [{}])[0]
        comps = {x.get("homeAway"): x for x in (c.get("competitors") or [])}
        if "home" not in comps or "away" not in comps:
            continue
        home, away = comps["home"], comps["away"]
        is_home = str((home.get("team") or {}).get("id")) == str(team_id)
        me = home if is_home else away
        opp = away if is_home else home
        st = (c.get("status") or {}).get("type") or {}
        hs, as_ = to_num(score_of(home)), to_num(score_of(away))
        result = None
        for_against = None
        if hs is not None and as_ is not None:
            mine, theirs = (hs, as_) if is_home else (as_, hs)
            result = "W" if mine > theirs else ("D" if mine == theirs else "L")
            for_against = f"{int(mine)}-{int(theirs)}"
        utc, bj = fmt_time(ev.get("date") or c.get("date"))
        matches.append(
            {
                "date_utc": utc,
                "date_beijing": bj,
                "home_away": "H" if is_home else "A",
                "opponent": side_name(opp.get("team") or {}),
                "score_for_against": for_against,
                "result": result,
                "status": st.get("state"),
                "detail": st.get("shortDetail") or st.get("detail"),
                "event_id": ev.get("id"),
                "league": (ev.get("league") or {}).get("abbreviation"),
            }
        )
    matches.sort(key=lambda m: m["date_utc"] or "", reverse=True)
    finished = [m for m in matches if m["status"] == "post"]
    upcoming = [m for m in matches if m["status"] == "pre"]
    take = finished[: args.last]
    out = {"league": league, "team": {"id": team_id, "name": display}, "recent": take,
           "upcoming": upcoming[:3], "all_count": len(matches)}
    if args.format == "json":
        print(json.dumps(out, ensure_ascii=False, indent=2))
        return 0
    print(f"球队: {display} (id={team_id}, {league}) | 最近 {len(take)} 场（新→旧；比分=本队-对手）")
    for m in take:
        print(
            f"  {m['date_beijing']} | {'主' if m['home_away'] == 'H' else '客'} vs {m['opponent']} | "
            f"{m['score_for_against'] or '-'} | {m['result'] or '-'} | {m['detail']} | {m['league']}"
        )
    if upcoming:
        print("接下来的比赛:")
        for m in upcoming:
            print(f"  {m['date_beijing']} | {'主' if m['home_away'] == 'H' else '客'} vs {m['opponent']} | {m['league']}")
    return 0


def main(argv=None):
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except Exception:
        pass
    ap = argparse.ArgumentParser(description="ESPN 公开接口速取足球数据（赛程/赔率/积分榜/球队近况）")
    ap.add_argument("--league", required=True, help="ESPN 联赛 slug（如 aus.1/eng.1）或常见中文名（如 澳超/英超）")
    ap.add_argument("--date", help="比赛日期 YYYY-MM-DD（按 UTC 日；默认今天，北京时间）")
    ap.add_argument("--home", help="主队名/缩写/id 的子串（可选）")
    ap.add_argument("--away", help="客队名/缩写/id 的子串（可选）")
    ap.add_argument("--standings", action="store_true", help="查联赛积分榜与联赛场均进球")
    ap.add_argument("--team", help="查某队最近战绩：team id 或队名子串")
    ap.add_argument("--last", type=int, default=6, help="--team 模式取最近多少场（默认 6）")
    ap.add_argument("--format", choices=("text", "json"), default="text", help="输出格式")
    args = ap.parse_args(argv)
    try:
        if args.standings:
            return cmd_standings(args)
        if args.team:
            return cmd_team(args)
        return cmd_scoreboard(args)
    except urllib.error.HTTPError as e:
        print(f"请求失败: HTTP {e.code} {e.reason} (URL: {e.url})")
        return 2
    except urllib.error.URLError as e:
        print(f"网络错误: {e.reason}")
        return 2


if __name__ == "__main__":
    sys.exit(main())

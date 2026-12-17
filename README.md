# football-match-predictor

DeepSeek Harness (DSH) 技能：足球比赛赛前预测流程。

用户给出任意对阵（中文音译队名也可以）时，按「先锁定场次 → 多源取证 → 泊松建模 → 赔率校准 → 概率化交付」输出胜平负、大小球和最可能比分；禁止照抄媒体预测。

## 内容

| 文件 | 说明 |
|---|---|
| `SKILL.md` | 技能主文件：铁律、执行原则、固定证据包、来源白名单/黑名单、子代理分工、建模与交付格式 |
| `scripts/fetch_match.py` | ESPN 公开接口速取脚本（赛程/状态/近况/积分榜/赔率），仅用 Python 标准库、无需 API key |
| `scripts/predict.py` | 泊松/Dixon-Coles 模型计算器：近况加权先验、欧赔去水、网格校准、正确比分校准、比分桶，支持 JSON 配置与 Markdown 输出 |
| `scripts/backtest_cs.py` | 正确比分校准回测（用 football-charts.com 的免费样本，数据不随仓库分发） |
| `scripts/test_predict.py` | 标准库 unittest：DC 修正、CS 去水、log-pool、参数回收自检 |
| `install.ps1` / `install.sh` | 一键安装到本机 DSH 技能目录 |

## 安装（换电脑后只需一步）

要求：已安装 `git`、`python`（3.8+），以及可用的 DSH 环境。

**Windows（PowerShell）**

```powershell
git clone https://github.com/2216100013/football-match-predictor.git "$env:USERPROFILE\.dsh\skills\football-match-predictor"
```

**macOS / Linux**

```bash
git clone https://github.com/2216100013/football-match-predictor.git ~/.dsh/skills/football-match-predictor
```

也可以先下载本仓库，再在仓库目录执行 `install.ps1` 或 `install.sh` 自动复制到技能目录。

装好后重启 DSH（或新开会话），在对话里说「阿德莱德联vs布里斯班」「预测：阿森纳 vs 切尔西 大小球」之类即可触发该技能。

> 如果本机 DSH 使用了自定义的技能目录，把仓库克隆到对应的 `skills/football-match-predictor/` 下即可。

更新技能：

```powershell
git -C "$env:USERPROFILE\.dsh\skills\football-match-predictor" pull
```

## 速取数据（ESPN 公开接口）

```powershell
# 某天赛程 + 单场状态/近况/赔率
python scripts/fetch_match.py --league 澳超 --date 2026-12-15 --home Adelaide --away Brisbane
# 积分榜 + 联赛场均总进球
python scripts/fetch_match.py --league aus.1 --standings
# 某队最近 N 场比分（时间衰减加权的输入）
python scripts/fetch_match.py --league aus.1 --team 5321 --last 6
```

`--league` 支持 ESPN slug（`aus.1` `eng.1` `esp.1` `ita.1` `ger.1` `fra.1` `uefa.champions` `chn.1` `jpn.1` `usa.1` `ksa.1` …）和常见中文名（澳超/英超/西甲/意甲/德甲/法甲/欧冠/中超/日职/美职/沙超）。加 `--format json` 便于程序处理；日期按 UTC 日。

输出包含：UTC 与北京时间、状态（`pre`/`in`/`post`）、场地、双方 form 与 W-D-L、DraftKings 1X2（开盘/收盘/当前 + 去水）、大小球线/水位/开盘线/收盘线、让球。赔率来自 ESPN 展示口，不是博彩公司官方盘；缺失字段为 `null`，不会补估算。

## 建模脚本

```powershell
# 直接给初始 xG
python scripts/predict.py --xg-home 1.58 --xg-away 1.46 --line 3.0 `
  --odds-home 2.39 --odds-draw 3.73 --odds-away 2.90 `
  --ou-over 1.97 --ou-under 1.92 --calibrate

# 一条命令从近况算初始 xG 并输出 Markdown 对照表
python scripts/predict.py --config match.json --format markdown
```

`match.json` 示例（`recent` 按新→旧；同时给 `xg_home/xg_away` 则以 xG 为先验；CLI 参数覆盖配置）：

```json
{
  "league_avg_goals": 2.69,
  "recent": {
    "home": {"scored": [0, 1, 2, 2, 0, 1], "conceded": [1, 2, 4, 2, 4, 3]},
    "away": {"scored": [1, 0, 2, 1, 2], "conceded": [0, 0, 1, 1, 1]}
  },
  "line": 3.0,
  "odds_home": 2.39, "odds_draw": 3.73, "odds_away": 2.90,
  "ou_over": 1.97, "ou_under": 1.92,
  "calibrate": true, "market_weight": 0.6, "calib_span": 0.4
}
```

`--format markdown` 输出：初始模型 / 市场去水 / 校准模型 / 最终（市场 60% + 模型 40%）对照表、大小球（给定线与 2.5 参考）、双方进球、Top 3 比分（含前三合计）和比分桶。赔率可写十进制（2.39）或美式（"+130"）。

### Dixon-Coles + 正确比分校准（可选）

有正确比分盘口时，在 `match.json` 里加上十进制赔率（键 `"主:客"` 或 `"主-客"`，**照抄该盘口挂牌的全部比分**，通常 30–40 个），并保持 `"calibrate": true`：

```json
{
  "correct_score_odds": {"0:0": 11.0, "1:0": 7.0, "1:1": 6.5, "0:1": 8.0},
  "cs_weight": 0.25, "cs_blend": 0.4, "cs_devig_power": 1.4
}
```

（上面只是字段示意，实际要填完整挂牌清单。）

脚本在原有 1X2+大小球 xG 校准之后，用正确比分 KL 项拟合 Dixon-Coles `rho` 并微调 xG，再在挂牌比分内做 log-pool（α=`cs_blend`）。也可以用 `--rho -0.05` / `"rho": -0.05` 固定 rho；不给 CS 赔率时退回独立泊松（`rho=0`）。
输出新增 `rho`、`top3_share`、`score_buckets`（主胜1球 / 主胜2+球 / 0-0 / 1-1 / 其他平局 / 客胜1球 / 客胜2+球）。

### 回测

`scripts/backtest_cs.py` 需要 football-charts.com 的免费样本（2. Bundesliga 2024-25，从 <https://www.football-charts.com/data> 的 “Free sample” 下载并解压），数据仅本地使用、不再分发：

```powershell
python scripts/backtest_cs.py --data-dir path/to/fc-odds-archive-sample-germany2-2024-25
python scripts/test_predict.py
```

2026-12 在 302 场上（bet365 收盘 1X2+OU、bet365.us 正确比分）：旧版 → Dixon-Coles+CS，
精确比分 log-loss 3.0284 → 3.0201（改善 0.0083，bootstrap 95% CI −0.0023 ~ 0.0191），
Top-1 比分命中 12.6% → 11.3%，1X2 Brier 0.6433 → 0.6401，RPS 0.2188 → 0.2182。
**提升很小且统计上不显著**（单场只有一个正确比分，本来噪声就大）；这套升级是让分布更合理，不是质变。

## 流程要点

1. **单一流程**：所有赛前预测都按固定证据包走：锁场次 + 赔率 + 积分/近况 + xG + H2H + 1 篇前瞻 + 伤停；单场目标 ≤2 次搜索 + ≤6 次页面抓取。
2. **同轮并发**：互不依赖的搜索、抓取、脚本调用一起发出；先脚本后网页，网页只补伤停、xG、H2H。
3. **锁定场次**：ESPN 接口 + 官方赛程/俱乐部/第二数据站确认；先看状态，已开赛就转实时/复盘。
4. **建模**：`L = 联赛场均总进球 / 2`，近 5–6 场进失球时间衰减加权（1.0、0.8、0.64…）得 att/def（截断 [0.6, 1.6]），
   `xG_home = 1.15 × L × att_home × def_away`，`xG_away = 0.85 × L × att_away × def_home`；
   用 `predict.py --calibrate` 在 ±0.4 内网格搜索拟合去水 1X2 与大小球盘口；最终 `0.6 × 市场 + 0.4 × 模型`。
   有 xG 时以 xG 先验为主口径，进失球模型做对照。
5. **子代理分工**：单场深挖/多场批量时可派 2–3 个 `subagent` 并行取证（赔率 / 战绩+xG / 伤停情报），
   输出契约见 `SKILL.md`；单场且时间紧时主 agent 自己并发抓更快。建模与结论始终归主 agent。
6. **交付**：锁定场次、胜平负、大小球、Top 3 比分、信心度，附 3–5 条带数字的理由和可点击来源。
7. **复盘**：赛后把预测与实际比分追加到工作区 `predictions.log.md`。

## 数据源备注

- 本环境实测不可用（2026-12）：`oddschecker.com`、`insights.betfred.com`、`oddalerts.com`、`fbref.com`、`odds.500.com/fenxi/shuju-*.shtml` 与 `yazhi-*.shtml`。skill 已把它们列入黑名单，跳过即可；网络环境不同可自行加回。
- 数据接口为 ESPN 的公开 JSON 接口，不是官方授权 API；接口结构变化时脚本可能需要小改。

## 免责声明

以上输出为概率估计，仅供参考；足球随机性高。请遵守所在地区关于博彩的法律法规。

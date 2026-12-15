# football-match-predictor

DeepSeek Harness (DSH) 技能：足球比赛赛前预测流程。

用户给出任意对阵（中文音译队名也可以）时，按「先锁定场次 → 多源取证 → 泊松建模 → 赔率校准 → 概率化交付」输出胜平负、大小球和最可能比分；禁止照抄媒体预测。

## 内容

| 文件 | 说明 |
|---|---|
| `SKILL.md` | 技能主文件，DSH 加载后按此流程执行 |
| `scripts/predict.py` | 泊松模型计算器 + 赔率去水 + 网格校准（仅用 Python 标准库，无需安装依赖） |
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

## 直接使用计算脚本

```powershell
python scripts/predict.py --xg-home 1.58 --xg-away 1.46 --line 3.0 `
  --odds-home 2.39 --odds-draw 3.73 --odds-away 2.90 `
  --ou-over 1.97 --ou-under 1.92 --calibrate
```

输出 JSON：基础 1X2 / 大小球 / 双方进球 / Top 比分、市场去水概率、校准后 xG 以及加权后的最终概率（默认市场 0.6 : 模型 0.4）。

## 流程要点

1. 先用英文/当地语言队名 + 联赛 + 日期 + 主客场，至少两个独立来源锁定场次；锁不定就列候选让用户选。
2. 取证：1X2 欧赔、大小球线、积分与近况、主客场拆分、伤停轮换、H2H、联赛场均进球基准。
3. 建模：`L = 联赛场均总进球 / 2`，进攻/防守系数按近 5–6 场时间衰减计算并截断到 [0.6, 1.6]，
   `xG_home = 1.15 × L × att_home × def_away`，`xG_away = 0.85 × L × att_away × def_home`。
4. 校准：用 `predict.py --calibrate` 在初始 xG ±0.4 内网格搜索，拟合去水后的 1X2 与大小球盘口；
   最终概率 = `0.6 × 市场 + 0.4 × 模型`。
5. 交付：锁定场次、胜平负、大小球、Top 3 比分、信心度，附 3–5 条带数字的理由和可点击来源。
6. 复盘：赛后把预测与实际比分追加到工作区 `predictions.log.md`。

## 免责声明

以上输出为概率估计，仅供参考；足球随机性高。请遵守所在地区关于博彩的法律法规。

---
name: t-late-session
description: 尾盘选股 (主板尾盘进场 / 次日早盘冲高离场). 8 条规则唯一实现在 tools/analysis/late_session_screener.py, 实盘与回测共用同一份. **唯一联网的选股 skill** (新浪实时快照, 单次 13 请求); 回测 0 网络. 触发词: "尾盘选股"、"14:30 选股"、"隔夜打板"、"尾盘进场".
user-invocable: true
allowed-tools:
  - Bash
---

> 📐 代码组织: [`architecture.md`](../../architecture.md)
> 📐 决策框架: [`.claude/skills/_shared/analysis_framework.md`](../_shared/analysis_framework.md)
> 📐 **命名规范: [`handbook/naming-convention.md`](../../handbook/naming-convention.md)** (7 条硬规则, 5 项 grep 验证)

> **单一事实源**: 8 条规则 + 全部阈值 = `tools/analysis/late_session_screener.py::SCREEN_RULES`。
> SKILL.md 只保留「啥时候用 + 跑法 + 关键约束 + 越界表」, 阈值口径看那个字典。

## 啥时候用

- 交易日 **14:30~15:00** 筛「今天冲高、明天早盘卖」的票
- 想知道这套规则在历史上到底赚不赚钱 (回测)
- ⚠️ **不是**筛「值得长期持有」的票 —— 那是 `/t-analyze` 的活

## 跑

```bash
# 实盘扫描 (出名单, 最常用)
bash tools/with_venv.sh python -m tools.storage.late_session_scan

# 名单落盘留档 (data/cache/late_session_signals/YYYYMMDD.json)
bash tools/with_venv.sh python -m tools.storage.late_session_scan --save-signals

# 放宽「在均价线上方时间占比」门槛 (默认 0.85; 0.70 实测多留几只)
bash tools/with_venv.sh python -m tools.storage.late_session_scan --min-above-average-ratio 0.70

# 回测 (0 网络, 走本地 parquet)
bash tools/with_venv.sh python -m tools.batch.late_session_backtest --years 2 --write-md
```

> ⚠️ **必须在 repo 根目录跑** —— `tools/with_venv.sh` 走相对路径, 换目录会找不到。
> ⚠️ **没有盯盘** —— 盯回踩 / 次日卖出盯盘 2026-12-02 已删 (`--watch` / `--exit-watch` 连同
> `--poll-seconds` / `--touch-ratio` / `--sell-target` / `--stop-loss` 一起移除)。**跑完就是名单, 下单靠人。**

## 关键约束

### 联网 (唯一例外的选股 skill)

- 源: 新浪 `hq.sinajs.cn` (实时快照, 400 只/请求) + `quotes.sina.cn` (5分钟K线, 每候选 1 个)
- 守门员白名单**只放行 2 个文件**: `tools/storage/sources/sina.py` + `tools/storage/late_session_scan.py`
- 开销: 单次扫描 **13 个请求 / ~430 KB / ~3s** (1 快照批 + 12 只候选的分钟线); **回测 0 请求**
- 不落 `data/history/` —— 新浪数据不污染 L1 历史层
- **回测必须 0 网络** (走 DataStore parquet), 别为了"更准"给回测加请求

### 8 条规则 (口径 = 数据来源)

| # | 规则 | 阈值 | 数据来源 |
|---|---|---|---|
| 1 | 主板 | 前缀 600/601/603/605/000/001/002/003 | 本地代码前缀 |
| 2 | 当日涨幅 | 3~5% | 快照现价 / **快照昨收** |
| 3 | 近 20 交易日涨停 | ≥9.8% | 本地日线 `pct_chg` |
| 4 | 量比 | >1 | 快照量 / 本地前 5 日均量 |
| 5 | 换手率 | 5~10% | 快照量 / 本地流通股本 |
| 6 | 总市值 | 50~200 亿 | 本地总股本 × 快照现价 |
| 7 | 在均价线上方时间占比 | ≥0.85 | 5分钟K线累计均价 |
| 8 | 回踩均价线 | 现价/均价 ∈ [1.0, 1.02] | 快照量额算均价 |

- **规则唯一实现** = `late_session_screener.py::evaluate_rules()` —— 实盘喂新浪快照, 回测喂本地日线,
  **两边输出必须逐位一致** (实测 12 只候选完全相同)。改阈值改 `SCREEN_RULES`, 别散到两个入口。
- **主板过滤已在预筛** (2026-12-02): 预筛池 894 → 379, 快照 3 个请求 → 1 个。规则层的 `rule_main_board` 保留 (回测共用)。

### 单位铁律 (最容易错的地方, 归一集中在 `_snapshot_to_standard_frame`)

- `stock_basic.total_share` / `float_share` = **万股** → 算市值 `×价/1e4`, 算换手 `×1e4` 回股数
- 日线 `vol` = **手** (→股 `×100`), 日线 `amount` = **千元** (→元 `×1000`)
- 新浪快照量 = **股**, 快照额 = **元**; 日均价 = 成交额/成交量 (两边同单位)
- **昨收必须用快照自带 `fields[2]`** —— 盘中本地日线还没有今天收盘价, 用本地推算会错一天

### 时机

- **14:30~15:00 跑才有盘中意义**; 盘后跑等于用收盘价 (已验证 14:55→收盘价差中位 0.000~0.012%, 几乎无损)
- 本地日线要更新到 T-1 → **报告给用户跑 `/t-sync-data`**, 不要自己跑 sync

### ⚠️ 回测结论 = 负期望 (出名单 ≠ 能赚钱)

- 1649 笔信号 (20241202~20261202), **7 组止盈止损参数全部亏损**。主口径 +2%/-1%:
  胜率 13.9% / 均收益 **-0.587%** / 中位 -1.00% / 止盈率 13.3% / 止损率 85.6%
- 根因 = **隔夜跳空负期望**: 信号日收盘买 → 次日开盘卖, 均 **-0.598%**, 中位 -0.646%,
  胜率 26.8%, **低开>1% 占 36.4%** (高开>1% 仅 11.0%), 最差 -13.65% (跌停开盘)
- 对照实验: 同信号改「次日开盘买」仍亏 (均 **-0.398%**) → 问题在**信号本身**, 不是进场时点
- 模拟器按止损价成交 → 实盘跳空低开 -3% 只能按 -3% 成交 → **实盘比回测更差**
- 改良方向 (未实现): ① 五档盘口承接强度 ② 改「次日低开再买」 ③ 逐条剔除 8 条规则做敏感性分析

## 🚫 本 skill 不做什么 (越界 = 违规)

> **用户说 `/t-late-session` = 只跑尾盘选股。跑完就停, 汇报名单, 结束。**
> "SKILL.md 没禁止" ≠ "可以做" —— 详见 CLAUDE.md「Skill 越界铁律」。

| ❌ 别做 | 为什么 |
|---|---|
| **不自己跑 sync** | 本地日线陈旧 → 报告给用户让他跑 `/t-sync-data`; sync 会拉到当天收盘, 盘中跑时口径会错 |
| **不改 8 条规则 / 阈值** | 阈值是调参后的固化口径, 想调 → 报告给用户 |
| **不擅自重跑回测** | 回测要几分钟, 用户没要求就别跑 (用户说过"不需要再跑回测") |
| **不报「建议买入」** | 回测证明期望为负 —— 只报名单 + 数据, 判断留给用户 |
| **不跑盯盘** | 盯盘功能已删, 没有这个 flag |
| **不把新浪数据落 `data/history/`** | 历史层只认 sync 落的 parquet; 名单只落 `data/cache/` |
| **不直接 import sina.py 到业务层** | 网络只在 `tools/storage/` 两个白名单文件里 |
| **不删历史名单 JSON** | `data/cache/late_session_signals/` 是复盘素材 |

## 📤 输出契约

跑完 stdout 里就有, **别再 grep md / 写脚本重算一遍**:

- 漏斗: `Step 0 本地预筛 → N 只` → `Step 1 快照 X/Y 只 (Z 个请求, Ns)` → `Step 2 全部条件通过 → N 只`
- 候选表 (stdout): 代码 / 名称 / 现价 / 涨幅 / 量比 / 换手率 / 总市值 / 近20日涨停 / 价均比 / 均价线上方占比 / 是否通过
- 末行: `→ 在均价线上方时间占比 ≥X% 的: N 只 (代码...)`
- `--save-signals` 额外落 `data/cache/late_session_signals/YYYYMMDD.json`
- 回测 (`--write-md`) 产物 `docs/research/late_session_backtest.md`

## 实测基线 (2026-12-02)

| 环节 | 数量 | 备注 |
|---|---|---|
| 预筛 | 379 只 | 主板 + 非ST + 市值区间 + 近20日涨停 |
| 快照 | 379/379, **1 个请求** | 主板过滤前是 894 只 / 3 个请求 |
| 候选 (过 8 条规则) | 12 只 | — |
| ≥0.85 均价线占比 | **1 只** (603936 博敏电子, 占比 0.917) | ≥0.70 → 7 只 |

## 跑后验证

```bash
# 改过代码才跑 (py_compile + 批量 import + pytest + guardrail + 命名规范)
bash tools/with_venv.sh python -m tools.verify
```

## 相关

- `/t-sync-data` (跑前必跑, K 线每日增量; 本 skill 自己不跑)
- `/t-analyze <code>` (对入选票深挖基本面 —— 尾盘选股不管基本面)
- `handbook/lessons/02-data-sync.md` (新浪例外条款的实测记录)

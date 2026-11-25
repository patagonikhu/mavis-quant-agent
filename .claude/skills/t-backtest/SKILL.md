---
name: t-backtest
description: 信号回测 — 扫描 N 年历史, 按「止盈+止损」双边模拟统计信号胜率. 0 网络, 走 DataStore. 触发词: "回测"、"信号胜率"、"历史统计".
user-invocable: true
allowed-tools:
  - Bash

> 📐 代码组织: [`architecture.md`](../../architecture.md)
> 📐 决策框架: [`.claude/skills/_shared/analysis_framework.md`](../_shared/analysis_framework.md)
> 📐 新 Strategy: [`strategy_recipe.md`](../../strategy_recipe.md)

> **单一事实源:** `tools/batch/batch_backtest.py` 模块 docstring(用法) + `--help`(参数 / 默认值)。SKILL.md 只保留"啥时候用 + 跑最小例子 + 关键约束"。

## 🚨 交易口径 (2026-11-19 用户拍板; **2026-11-25 用户拍板调参**, 强制, 全项目回测统一)

**回测一律走 `tools/analysis/trade_simulator.py` 的双边模拟, 不许自己另算。**

| 项 | 口径 | 参数 (默认值) |
|---|---|---|
| 入场 | 信号**次日开盘** | `--entry next_open` |
| 止盈 | 入场后 ≤N 个交易日内, 盘中**最高价**触及 **+10%** → 止盈成交 | `--target` (10) |
| 止损 | 入场后 ≤N 个交易日内, 盘中**最低价**触及 **−5%** → 止损成交 | `--stop` (5) |
| 移动止损 | 浮盈峰值达 **+5%** 后转保护模式: 保护价 = 入场价 × (1 + 峰值浮盈 × 50%); 盘中跌破 → 移动止损成交 | `--trailing-activate 5 --trailing-drawdown 0.5` |
| 分批止盈 | 浮盈达 **+5%** → 先卖 **一半** 落袋, **剩余仓位止损上移到成本价** (保本) | `--partial-take-profit 5 --partial-size 0.5` |
| 观察期（主观「苗头不对」的量化版） | 浮盈达 **+5%** → **次日起**收盘价满足条件就走: `ma_break`=跌破 MA5 / `down_day`=连涨中断 / `breakeven`=跌回成本价 | `--observe-activate 5 --observe-exit ma_break` |
| 到期 | 都没触及 → 第 N 个交易日**收盘价**平仓 | `--days` (20) |
| 同日双触 | 保守按**止损** (盘中先后不可知) | |
| **胜率** | **实际盈亏 > 0 的比例** | |

> ⚠️ **这六个参数是「一组」, 必须同比例动** (2026-11-25 实测, 三组对比见下):
> 止盈/止损放大而三个小止盈参数不动 → 策略退化成「赚 2% 就跑」。
> 用户拍板: **三组一起放到 5%** (即上面表的默认值)。

⛔ **两种错法, 一律不许**:
1. ❌ 「未来 N 天最高涨幅」当收益 —— 一只票先跌 20% 再涨回 +50%, 你拿不到 +50%
2. ❌ 「N 天后收盘价 vs 买入价」当胜率 —— 掩盖了路径里的止损, 亏的票全记成「持有到期」

⚠️ **看胜率必须同时看均收益**: 止损 −5% / 止盈 +10% → 盈亏平衡胜率 = 5/(5+10) = 33.3%。
   但 **均收益是最终裁判** (它把胜率×盈亏比×持有期全折算进去了) ——
   实测 B 组 (止盈 +10% 但小止盈仍 2%) 胜率虚高到 71.4%, 均收益却最低 (+0.20% vs +0.46%) → 假赢家。

**三组实测 (2026-11-25, 5 年 / 行业双前三 884 只 / 39,042 笔)**:
| 组 | 止盈/止损 | 小止盈 | 胜率 | **均收益** | 中位 | 止盈率 | 分批落袋 |
|---|---|---|---|---|---|---|---|
| A | +5/-3 | 2% | 59.6% | +0.28% | +1.00% | 23.0% | 45.7% |
| B | +10/-5 | 2% | **71.4%** | **+0.20%** | +1.00% | 9.2% | **69.2%** |
| **C (默认)** | **+10/-5** | **5%** | 52.3% | **+0.46%** | +2.50% | 16.9% | 44.3% |

⚠️ **移动止损的保护价基于「前一日收盘时的浮盈峰值」** —— 实盘只能挂前一天的价, 当天新高当天挂不了单。

⚠️ **分批止盈后剩余仓位止损移到成本价** —— 股价原地不动在成本价上也会被反复触及而离场 (实盘挂单语义, 不是 bug)。

⛔ **别把「+2% 就全卖」当策略**: 止盈 +2% / 止损 −3% → 盈亏比只有 0.67:1,
   **盈亏平衡胜率 = 60%**。实测胜率 58.7% → **均收益是负的**。
   「胜率 58.7%」听着像赢家, 实际是亏的 —— **这就是为什么胜率必须配盈亏比看**。

⚠️ **主观判断（「我看苗头不对」）必须量化成收盘价可判定的规则**, 否则无法回测也无法复现。
   实测三种量化版 (MA5破位 / 连涨中断 / 跌回成本) 的均收益都 ≈ 基线 (+0.12~0.14%),
   **输给盘中的移动止损 (+0.30%)** —— 因为观察期要等收盘才判, 晚一个价位且跳空处理不了。
   → **想保护浮盈就用盘中保护单 (移动止损), 别靠盯盘**。

> 旧口径的 `--threshold` 已删除 → 改用 `--target` (止盈位)。
> 其它回测脚本 (blowout 业绩杀) 是**另一套信号** (业绩暴增季报), 用同一模拟器但
> **没启用**三个小止盈参数 (只有固定止盈止损) → 见 `tools/batch/backtest_blowout.py`。

## 🚨 样本口径 (2026-11-19 用户拍板, 强制): **只测行业龙头**

> 用户原话: 「回测你只测龙头吧, L3 前 10% 的, 杂毛我感觉很垃圾, 或者回测你只测 L3 前三名的」

| 参数 | 口径 | 含义 |
|---|---|---|
| `--industry-leader-rank 3` (**默认**) | 行业内**总市值名次** AND **流通市值名次** 都 ≤ 3 | **绝对**口径: 行业 3 家还是 30 家, 前 3 名就是前 3 名 |
| `--industry-leader-pctile 10` | 行业内**总市值分位** ≤ 10% | **相对**口径: 10 只行业只进第 1 名, 30 只行业进前 3 名, 50 只行业进前 5 名 |
| `--industry-leader-rank 0` | 不过滤 (全池) | 想看「杂毛表现」时用 |

- 两套口径**互斥** (同时传 → 直接报错退出; 混用 = 门槛含义随行业规模漂移, 结果没法复现)
- 判定实现: `tools/analysis/industry_position.py::is_industry_leader` /
  `is_industry_leader_by_percentile` (与 `/t-wyckoff-a2m` 的 strict 档**共用同一份**)
- ⚠️ 排名用**当前** 120 交易日窗口 → 拿它过滤 5 年历史 = **未来函数偏差**
  (当年龙头但现在衰落的票被剔, 当年杂毛但现在龙头的票被留) → 结果**略偏乐观**
- ⚠️ 判定不了行业地位 (不在 SW2021 成分表 / 窗口末日没市值) → **剔除**, 不进分母

## 🚨 信号口径: 「当前 stage」vs「A→M 转变日」

两种信号**差一个量级**, 别混:

| 口径 | 参数 | 建仓时机 | 含义 |
|---|---|---|---|
| 持续买入 | `--signal Markup` | 当前 stage = Markup 的**每一天** | 「在拉升期一直拿着」→ 同一段行情反复建仓 |
| **转变日** | `--transition loose\|strict` | **stage 转入 Markup 那天** | 「突破那一刻进」→ 每段行情只建一次仓 |

- `--transition loose`: 前一交易日 stage ≠ `Markup` 且当日 = `Markup` (含从 `?` 转进)
- `--transition strict`: 前一交易日 = `Accumulation` 且当日 = `Markup`
- 前一交易日没缓存 → **判定不了 → 不算** (宁可少算, 不猜)
- `--first-transition-only`: 每只票只取**第一次** A→M 转变
- `--signal` 与 `--transition` **互斥** (同时传报错)

判定实现: `tools/analysis/analysis_result_signals.py::is_markup_transition` (纯函数)

## 用法

```bash
# 单信号
... --signal Accumulation / Markup / Distribution / Markdown

# 组合 (AND)
... --signal Markup --signal Distribution

# A→M 转变日入场 (次日开盘)
... --transition loose --all --days 20
... --transition strict --first-transition-only --all

# 关键参数 (默认值已是 C 组口径: +10%/-5% + 小止盈 5%, 不用重复传)
... --days 20                       # 持有 20 天
... --trailing-activate 5 --trailing-drawdown 0.5  # 移动止损: 浮盈 +5% 后回撤一半就走
... --industry-leader-pctile 10    # 换成「行业内前 10%」口径
... --industry-leader-rank 0       # 不过滤龙头 (全池都测)
... --entry signal_close          # 改用信号当日收盘入场 (历史口径, 偏乐观)
... --lookback 5                  # 回看 5 年
... --codes 300274                # 指定股票
... --all                         # 全 watchlist
... --portfolio                   # 仅持仓
... --write-md                    # 写 docs/backtest-*.md
```

## 关键约束

- **0 网络**, 走 `DataStore` + `AnalysisEngine.analyze_history()` 入口 (不绕过)
- **5 年 backfill**: 跑前先 `python -m tools.storage.sync --cache`
- ⚠️ **改过威科夫判定口径后, `sync --cache` 不会重算旧 stage** ——
  cache 只存 `wy_stage`, 过期判据是 `kline_hash` (K 线不变 → hash 不变) → 永远判「不 stale」。
  必须 `warmup_cache(full=True, batch_size=2000)` 全量重建, 否则回测测的是**旧口径**。
  重建后**抽样自检**: 抽几只票用当前代码 `analyze_history` 重算 stage, 跟 cache 里的比对。
- **缓存命中**: 7 只持仓 × 1250 天 × 7 strategy ≈ 3.5 分钟 (无 cache) / 秒级 (有 cache)
- **信号类别**: 威科夫阶段 (Accumulation / Markup / Distribution / Markdown)

## 🚫 本 skill 不做什么 (越界 = 违规)

> **用户说 `/t-backtest <signal>` = 只回测这个信号。** 跑完就停, 汇报结果, 结束。
> "SKILL.md 没禁止" ≠ "可以做" —— 详见 CLAUDE.md「Skill 越界铁律」。

| ❌ 别做 | 为什么 |
|---|---|
| **不换信号 / 不改止盈止损参数** | 用户给哪个信号、哪套参数就回测哪个。结果难看 → 报告事实, **别自己调参重跑** (调参 = 改结论) |
| **不退回旧口径** | 「N 天后收盘价」/「未来 N 天最高涨幅」算胜率 → 用户 2026-11-19 明确否掉, 详见上面「交易口径」 |
| **不自己改龙头门槛** | 龙头门槛 (rank / pctile) 已固化 → 换门槛 = 改投资口径, 必须用户拍板 |
| **不加 `--write-md` / `--all` / `--portfolio`** | 用户没要就不加。想加 → 问一句, 等答复 |
| **不跑 `/t-analyze` 或别的 skill** | 回测只出统计, 不出单只详报 |
| **不改回测代码 / 缓存 schema** | 发现 cache 命中率异常 / 逻辑有问题 → **报告给用户**, 不自己改 |
| **不静默跳过缺失日期** | 缺数据要**在结果里显式说明** (缺多少 / 影响哪段), 别让分母被偷换 |

> ✅ **例外**: 上面「关键约束」里声明的 `sync --cache` 预热属本 skill 自身流程, 可以跑。

> 通用原则见 CLAUDE.md「Skill 越界铁律」: 不改代码只报告 / 不追加用户没要的 flag / 不自己跑 sync。

**📤 输出契约** (跑完 stdout 里就有, **别再去 grep md / 重算一遍**):
- stdout 已有「成交笔数 / 缓存命中 / 离场构成 (止盈·止损·到期) / 胜率 / 均收益」
- **按票明细要 `--write-md` 才落盘** —— 用户没要就别加, 也别自己再算一遍胜率

## 输出

- stdout: 成交笔数 / 止盈率 / 止损率 / 到期率 / **胜率 (实际盈亏>0)** / 均收益 / 平均持有天数
- `--write-md`: `docs/backtest-{信号名}.md`

## 相关

- `/t-analyze` / `/t-sync-data` / `tools/batch/batch_backtest.py` (回测引擎) / `tools/analysis/trade_simulator.py` (交易模拟口径) / `tools/storage/caches/analysis.py` (分析结果缓存)

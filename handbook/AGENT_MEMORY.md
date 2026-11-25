# Mavis Project Cheat Sheet (8-24, 极简)

> ⚠️ 严格纪律: 每条事实必须这轮 grep 验证。memory 不当真理用。

---

## 入口 (grep 验证过)

- **项目根**: `/Users/I514959/workspace/mavis-quant-agent/`
- **数据**: DataStore (tools/storage/store.py, DAO 层) → `data/history/{daily,stk_factor,financials,stock_basic,etf,sw_index}/`
- **同步**: `tools/storage/sync.py` (8 个正交 flag: kline/stk-factor/stock-basic/financials/cache/etf/sw-index/all-data, 默认 --auto)
- **分析引擎**: `tools/analysis/analysis_engine.py` 3 个 strategy 类 (wyckoff/technical/finance)
- **活 skill**: `.claude/skills/{t-analyze, t-sync-data, t-backtest, t-factor-5y, t-finance-earnings-blowout, t-wyckoff-a2m, t-etf-wyckoff-a2m, t-guardrail}/` (2026-11-02 删 t-near-low / t-finance-roc-ey; 2026-11-04 删 t-rsi6-tech; 2026-11-05 更正: t-concept-macd 从未存在, 实际是 t-factor-5y / t-wyckoff-a2m)
- **已删 skill (禁止复活, 2026-11-02 批)**: `t-watchlist` / `t-monitor` / `t-sector` / `t-etf` / `t-chain` / `t-checklist` / `t-bottleneck` / `t-trigger` / `t-rotation` / `t-ranking` / `t-near-low` / `t-roc-ey`; 另 2026-11-04 删 `t-rsi6-tech`
- **项目教训**: [`handbook/project-lessons.md`](project-lessons.md) = 索引页 → 5 个主题分册在 `handbook/lessons/` (一句话摘要在 `lessons/README.md`)
- **批量分析**: `tools/batch/t_analyze_all.py` (4 worker 并发)
  - blowout 段: 先用 `tools/batch/blowout_markup_screen.py` 筛**日线 stage == Markup** 的票
    (口径同源: `analyze_history` → `raw["wyckoff"]["3period"]["daily"]["stage"]`),
    只有命中的出详报 → `docs/blowout/`; 其余不落 md、不进主汇总
- **单只分析**: `tools/batch/t_analyze_one.py --code <code>` (新加, 829 行详报)
- **威科夫判定等价性验证**: `tools/batch/wyckoff_stage_snapshot.py` (`--out` 建快照 / `--compare A B` 对比)
  → 改 stage_factor / 调阈值 / 改渲染器威科夫段**前后各跑一次**, 比对判定摘要 (judgment_sha256)
  (2026-11-23 重构时用它证明 199 只 425,666 条判定零差异)

## 纪律 (8-24 固化)

- 引用 memory 前**必须 grep 验证**
- 说"line X 做了 Y"必须当场有 grep 输出
- 找不到老实说"没找到", 不补 plausible
- 不以"我记得/应该是"开头
- 错就老实说"我之前是瞎编的"

## 验证预算 (2026-11-10 固化, 事故: 一次改动烧掉 8 分钟纯验证)

**一条命令**: `bash tools/with_venv.sh python -m tools.verify` → **9.4s** 跑完
py_compile 全仓 + 19 模块批量 import + pytest + guardrail 4 项 + 命名规范 grep。
加 `--full` 才叠全市场扫描。

| 改动类型 | 跑哪层 | 成本 |
|---|---|---|
| 文案 / docstring | fast | 9s |
| 共享 helper / 渲染器 / 过滤器 | fast | 9s |
| 过滤链口径 (候选池 / 门槛) | fast + **扫描 1 次** | 30s |
| 详报落盘 / 目录结构 | fast + **扫描 + 详报 1 次** | 40s |

**实测成本** (2026-11-10): pytest 8.3s · 19 模块批量 import **0.4s** · guardrail 4 项 0.6s ·
py_compile 0.04s · 命名规范 grep 0.05s · 全市场扫描 15s · 全量详报 6s (2026-11-10 并行化后)。

**⛔ 铁律**:
- **全量一个改动会话只跑 1 次, 放最后** —— 中间步骤跑 fast 就够
- 19 个脚本 import **用批量单进程**, 别开 19 次 python (差 100 倍)
- 改同一特性的连续步骤 (如「档位重排」+「目录切分」) **合并验证**, 别各跑一次全量
- 命名规范 grep 只对**本次新增行** fail, 历史遗留只 warn (全扫会每次都红)

## 回测口径 (2026-11-25 固化, 6 个参数是一组)

`tools/batch/batch_backtest.py` 默认 = **止盈 +10% / 止损 -5% / 移动止损激活 5% / 分批止盈 5% / 观察期 5%**。
⚠️ **必须同比例动** —— 只放大止盈而小止盈不动 → 策略退化成「赚 2% 就跑」,
实测胜率虚高到 71.4% 但均收益从 +0.46% 掉到 +0.20% (假赢家)。
→ **看胜率必须同时看均收益** (均收益 = 最终裁判, 已折算胜率×盈亏比×持有期)。

⚠️ **改威科夫判定口径后 cache 不会自动失效** (cache 只存 wy_stage, 过期判据是 kline_hash)
→ `sync --cache` 不重算旧口径 → 必须 `warmup_cache(full=True, batch_size=2000)` 全量重建 + 抽样自检。

## v6.2.4 重构教训: stk_factor 接 auto 链路 (2026-09-22 修)

**症状:** 用户每天跑 `--auto`(默认行为),stk_factor 静默跳过 14 天不断流,直到用户手动查才发现。

**根因:** v6.2.4 把 `daily_basic` 重构成 `stk_factor_pro`,只加了 `--stk-factor` 手动 flag,但:
- `detect_stale_flags()` 的 `flags` 字典里没加 `stk_factor` key
- 检测函数没读 `STK_FACTOR_DIR`
- `action_auto()` 真跑分支没接 `action_stk_factor`

**修法:** `tools/storage/sync.py` 三处改动:
1. `flags` 字典加 `stk_factor: False`
2. `# 4. stk_factor` 检测块(读 parquet metadata `done_dates` 合并集,距今天 ≥ 1 天 → True)
3. `action_auto()` 加 `if flags["stk_factor"]: action_stk_factor(force=False)`

**铁律:** 任何新增的 sync action flag,**必须同步在 `detect_stale_flags()` + `action_auto()` 两处加**。加完跑 dry-run 模拟 stale 场景验证。

**验收:** `python -c "from tools.storage.sync import detect_stale_flags; print(detect_stale_flags())"` 应该带 `stk_factor` key。

## v6.3.0 命名规范 (2026-09-24)

详见: [`handbook/naming-convention.md`](naming-convention.md) (158 行, 7 条硬规则 + 5 项 grep 验证)

## 周期口径真源: 威科夫日线/周线 (2026-11-05 修 BUG 后固化)

**症状**: 报告「周线分析」段的威科夫判定 (阶段/强度/基础指标/公式代入值) 显示的是**日线**数据。
「因子 × N 周期 综合矩阵」的周线列同样错显日线。67 只样本: 47% stage 不一致、53% strength 不一致。

**根因**: analysis dict 里**从来没有** `wyckoff_weekly` 这个顶层 key (它只是 `RawContext`
上的字段, 没进 raw), 所以 `s5.get("wyckoff_weekly") or s5.get("wyckoff")` 永远 fallback 到日线。

**铁律**:

| 要什么 | 从哪取 |
|---|---|
| 日线威科夫判定 | `raw["wyckoff"]` |
| 周线威科夫判定 | `raw["wyckoff"]["3period"]["weekly"]` |
| 周线 sub_events | `raw["wyckoff"]["sub_events_by_period"]["weekly"]` |
| 周线 bars (公式代入) | `ctx.weekly` → `RenderData.weekly_kline` |

**禁止**: `s5.get("wyckoff_weekly")` —— 这个 key 不存在, 写了就等于静默退回日线。
`analysis_result_signals.py` 是**对的**样板 (用 `p3 = wy_raw.get("3period")`)。

**死代码坑**: `WyckoffStrategy.analyze(ctx)` **没有任何生产调用** —— 全链路
(report_renderer / t_analyze_one / t_analyze_all / factor_5y / batch_matrix /
caches/analysis) 都走 `AnalysisEngine.analyze_history()`。两者子事件扫描口径不同:
`analyze_history` 传 `precomputed_arrs` → detector 里 ma200 取 `arrs['ma_window']` (250 均线);
`analyze()` 不传 → detector 内部 `sum(c[i-200:i])/200` (真 MA200)。
→ 实测 67 只里 **1 只日线 + 8 只周线** 判定不同 (死路径更宽松, 多认出 EVR)。
**验证口径时必须用 `analyze_history`, 用 `WyckoffStrategy().analyze()` 会得到错数。**

**周线段文案单位**: 生产侧 `rally_60` / `rally_30` 是**按周期 bars** 算的 (周线段 = 60 周/30 周),
报告里写「60 日」是错的 → renderer 用 `period_unit` 参数 (日/周) 分开。
(2026-11-24 起方向判定统一成 rally; `slope_60` / `trend_30` 只作参考口径, 不再参与判定。)

**「已启动」门槛分档 (2026-11-24)**: 个股 `RALLY_START_MIN_PCT = 5.0` / ETF `RALLY_START_MIN_PCT_ETF = 2.5`
(按分位对齐 p65 —— rally 分布 ETF 整体左移, 同一门槛对 ETF 相当于 p14 → ETF 命中 3→0)。
真源 = `tools/factors/wyckoff/helpers.py`; 传递链 = `wyckoff_judge(start_min_pct=)` →
`base.start_min_pct` → `factor_values['rally_start_min_pct']` → 渲染器 `_start_min` (只读不算)。
判定「是不是 ETF」用 `DataStore.get_etf_basic(code)`, **不用代码前缀猜**。
→ 唯一一处按标的类型分档的判定阈值, 别扩散。

## 威科夫强度简写记法 (2026-11-05)

报告「因子历史走势」表的「威科夫强度」列, 原「A天(日/周)」列改造而来
(原内容 = 连续累积天数, 已连同 `accum_days_daily/weekly` 一并删除)。

**记法**:

| token | 含义 |
|---|---|
| `m` | Markup 严格门 (strict) |
| `m1` | Markup 弱信号门 (weak) |
| `m2` | Markup 加分线 (extra_only) |
| `mf1` | Markup **fallback1** 兜底 (4 项软条件) |
| `mf2` | Markup **fallback2** 兜底 (sub-event + rally_60>5 + rally_30>5, 从区间最低收盘价起算) |
| `A` | Accumulation (不分强弱档, 一律 A) |
| `D` | Distribution (不分强弱档, 一律 D) |
| `—` | 未判定 (stage=`?` 或 strength=`none`/缺失) |

**单一事实源**: `tools/factors/wyckoff/helpers.py::strength_token(stage, strength, channel)`。
renderer **只读不算**, 不自己查表 —— 映射下沉生产侧是硬规则。

**必须带 stage**: 同一 strength 档在不同 stage 语义不同 (Accumulation 的 weak 也显示 `A`)。
**必须带 channel**: `stage_strength` 把 `fallback1` / `fallback2_markup` 都塌成 `strength="fallback"`,
光看 strength 分不出两档兜底 → 必须读生产侧 `channel` 字段 (`stage_factor.py` 直出) 才能分成 mf1 / mf2。
**判定逻辑不动**: `stage_factor.py` 未改, strength / channel 复用 commit `0f76fe8` 已加的字段。

**⚠️ main_weak ≠ fallback1** (实测易混): 两者是**串行链上互斥**的两端 ——
`main_weak` 是主路径 (三阶段至少一个得分), `fallback1` 只在主路径**全 0 分**时才被评估 (`elif`)。
AST 插桩实测 38 只样本: `main_weak` 26 只 / `fallback1` **0 只**, 交集 0 —— 结构上不可能重叠。

**列序**: 日期 → 收盘 → **威科夫(日/周) → 威科夫强度 → 子事件(日/周)** → RSI6 → MACD → ...
`FACTOR_HISTORY_HEADER` 是 20 列的唯一真源, sep 按其自动算列数。

> 2026-11-04 改: 威科夫 3 列从「MA偏离」右边移到「收盘」右边 (用户要求威科夫信息靠前, 紧跟价格看)。
> 改列序只需动 2 处 —— header 常量 + `_format_factor_row` 的 `line` 拼接, **必须严格同步**, 否则列错位。
> 验证: 改动前后按列名对齐逐格比对 (2880 cell 应 0 差异)。

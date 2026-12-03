# A→M 扫描 / watchlist

> 本文件是 `handbook/project-lessons.md` 的主题分册 (04-a2m-scan.md)。
> 索引 (全 47 条一句话摘要) 见 [`handbook/lessons/README.md`](README.md)。
> 用法: **grep 查**, 不用通读 —— 提到具体话题先在这里搜关键词。

---


### /t-wyckoff-a2m: compute_factor_history 只算威科夫, 不算其他因子 (2026-10-16 固化)
Type: rule
> **摘要:** 它只算威科夫, 别指望它给别的因子

**铁律:** `/t-wyckoff-a2m` skill 跑全市场扫描时, **compute_factor_history 只算 wyckoff stage 一个因子**, 不要拉满 8 指标 (PE/PB/RSI/KDJ/MACD/BOLL/ATR/量比).

**为什么:**
- A→M 判定只依赖 wyckoff stage 分类 (Accumulation / Markup / Distribution)
- 拉满 8 因子 = 80% 算力浪费 (其他 7 个跟 A→M 无关)
- 跑全市场 5812 只时, 拉满 8 因子 = ~8x 慢 (60s → 480s)

**反例 (2026-10-16 初版差点犯):**
- factor_5y.py 走 `compute_factor_history(ctx, step, lookback=1250, history=history)` 拉满 8 指标
- wyckoff_a2m_scan.py v1 已经直接调精简版 wyckoff_judge (不算 sub_events) 绕开了
- 如果哪天扩展到用 compute_factor_history, 记得传 `factors=['wyckoff']` 或类似白名单参数

**apply when:** 任何批量扫威科夫阶段 / 阶段转变的脚本. 不要复用 factor_5y 的 compute_factor_history 调用方式 (它会拉满 8 指标).

### /t-wyckoff-a2m: 不要自己写估值/PE/财务过滤策略 (2026-10-16 固化, 用户纠错)
Type: rule
> **摘要:** 复合过滤复用现有 `/t-*` skill, 别在扫描器里新加子模块 (用户纠错)

**铁律:** `/t-wyckoff-a2m` 的 A→M 扫描命中后, 想要"PE 低估 + A→M" / "业绩暴增 + A→M" 之类的复合过滤, **复用现有 `/t-*` skill**, 不要在 wyckoff_a2m_scan.py 里新加 PE/估值/fflow 子模块.

**为什么:**
- 现有估值链路: `/t-finance-roc-ey` (PE 静态 + ROC/EY 盈利质量, ~~PEG/DCF L~~ 已于 2026-11-02 整档删除) + `/t-finance-earnings-blowout` (业绩)
- 复合过滤 = A→M 名单 + 上面 skill 的交集 (LLM 端用 watchlist 交集或 md grep 都行)
- 重复造 = 8x 慢 + 数据一致性漂移 + 多维护点

**反例 (2026-10-16):**
- LLM 提: "加 --with-pe flag, 命中 A→M 后只补算 PE 过滤 PE>50"
- 用户反驳: "不要自己写策略, 你没记性么? 这是重复造轮子"
- v1 精简版 `_stage_at()` 自己重算 MA + is_uptrend 阈值, 跟 stage_factor.wyckoff_judge 1:1 但不是同一份代码
- v1 10x 提速的代价 = 跟 /t-analyze 详报数据漂移风险 (详报报 Accumulation, 扫描报 Markup)
- 用户再次纠错: "wyckoff_a2m_scan.py 要复用 compute history"
- v2 改: 走 AnalysisEngine(strategies=[WyckoffStrategy]) + compute_factor_history, 跟 /t-analyze 100% 一致

**正确做法:**
- A→M 命中 → 落 docs/wyckoff-a2m.md 名单
- 跟 `/t-finance-roc-ey` 输出的 4 季财务大表 grep 交集
- 跟 `/t-finance-earnings-blowout` 输出的暴增名单 grep 交集
- ~~跟 `/t-rsi6-tech` 输出的技术超卖名单 grep 交集~~ (2026-11-04 该 skill 已下线, 技术超卖改走 `/t-analyze` 单只详报看 RSI)
- 复合结果在 LLM agent 端拼, 不在 wyckoff_a2m_scan.py 里拼
- /t-wyckoff-a2m 内部: 复用 AnalysisEngine + compute_factor_history, **不自己写 stage 判断器**

**apply when:** 任何 `/t-wyckoff-a2m` 的"扩展"想法 (加 PE / 加 KDJ / 加 fflow 子过滤), 都先 grep 现有 `/t-*` skill 是否已有同类输出, 复用, 不新写. /t-wyckoff-a2m 内部也禁止自己写阶段判断器, 必须复用 compute_factor_history.

### /t-wyckoff-a2m: 1 次 SQL 全市场 K 线 + 1 次 sub_events 全段扫 + 缓存 (2026-10-16 v6 固化)
Type: rule
> **摘要:** 性能基线: 1 次 SQL + 全段扫 + 缓存 → 全市场 ~30s

**铁律:** 批量扫威科夫阶段转变 (`/t-wyckoff-a2m` 风格) 必须用 v6 batch 模式, 不要在循环里调 DataStore / scan_sub_events 多次.

**正确链路 (v6, 全市场 ~25s):**
```python
# 1. 1 次 SQL 拿全市场 K 线 (替代 5812 次 DataStore.get_kline 各读 27 parquet)
sql = """
    WITH ranked AS (
        SELECT ts_code, trade_date, open, high, low, close, vol, pct_chg,
               ROW_NUMBER() OVER (PARTITION BY ts_code ORDER BY trade_date DESC) AS rn
        FROM read_parquet('data/history/daily/*.parquet')
    )
    SELECT ... FROM ranked WHERE rn <= 250 ORDER BY ts_code, trade_date
"""
df_all = duckdb.execute(sql).fetchdf()  # 0.5s 拿 5812 票

# 2. 1 次 scan_sub_events 全段扫 (as_of_idx=None) + 缓存
sub_events_all = scan_sub_events(closes, highs, lows, vols, o=opens, pct_chg=pct_chgs, as_of_idx=None, ...)

# 3. 循环每只, 不同 as_of_idx 时 过滤 sub_events (i <= as_of_idx), 传 precomputed_sub_events_raw
for k in range(lookback + 1):
    as_of_idx = n - lookback - 1 + k
    sub_events_filtered = [e for e in sub_events_all if e['idx'] <= as_of_idx]
    result = WyckoffStageFactor().compute(df, as_of_idx=as_of_idx, precomputed_sub_events_raw=sub_events_filtered, ...)
```

**反例 (v5, 全市场 ~2 分钟):**
```python
# 错: 循环每只票 6 次调 WyckoffStageFactor.compute, 每次都重扫 sub_events
for k in range(6):
    result = WyckoffStageFactor().compute(df, as_of_idx=as_of_idx)  # ❌ 内部又扫一遍 sub_events
```
5x 慢. 原因: scan_sub_events 是 O(n) 扫 250 根 K 线 + 9 种 detector, 循环里调用就重复 6 次.

**反例 (v4, 全市场 ~7 分钟):**
```python
# 错: 5812 次 DataStore.get_ctx → 内部 5812 次 _read_kline 各读 27 parquet 文件
for code in codes:
    ctx = DataStore.get_ctx(code)  # ❌ 5812 次重复 parquet read
```
200x 慢. 原因: duckdb 每次 query parse + 元数据查询 + read 27 文件, 即使内部有缓存, 5K+ 次累积也是分钟级.

**关键 API:**
- `WyckoffStageFactor().compute(df, as_of_idx=N, precomputed_sub_events_raw=events)` — stage_factor.py 已支持
- `scan_sub_events(..., as_of_idx=None)` — 扫整段; as_of_idx=N 时扫到 i <= N
- stage_factor.py line 427 fix: `self.config` → `getattr(self, 'config', {}) or {}` (直调 WyckoffStageFactor 不再 `?`)

**apply when:** 任何批量扫威科夫阶段 / sub_events / 阶段转变的全市场脚本. /t-wyckoff-a2m 的 v6 是参考实现.

### /t-wyckoff-a2m: 走 WyckoffStageFactor.compute() 直调会数据漂移, 必须用 AnalysisEngine (2026-10-16 固化)
Type: rule
> **摘要:** 必须用 AnalysisEngine, 直调 compute() 会数据漂移

**铁律:** `/t-wyckoff-a2m` 判定 stage 必须走 `AnalysisEngine(strategies=[WyckoffStrategy]).analyze_history()` 链路, **不能直接调 WyckoffStageFactor().compute()**.

**反例 (v6 直调, 2026-10-16):**
- 我为了"快"绕开 AnalysisEngine, 直接调 `WyckoffStageFactor().compute(df, as_of_idx=i, ...)` 拿 stage
- 实测 000301: v4 报 09-28~10-12 Accumulation (有 A→M 转变), v6 直调报全 Markup (漏报)
- 漂移 30%+: 654 只当前 M 票, v6 直调全部判 5 天都 M, v4 报 0 命中, 实际 v4 能找到 A→M 转变

**根因 (深度调查后):**
1. **window 参数差异**: v4 (WyckoffStrategy.analyze_history) 内部用 `_judge_full(c, h, l, v, sub_events, window, period_label)`, c = closes[-window:]; v6 直调传 window=min(250, n) 跟 v4 一致, 但传 window=n (1520 根) 会算全段 MA200, 跟 v4 算最近 250 根 MA200 不一样.
2. **precomputed_sub_events_raw 语义**: 传全部历史 sub_events (e['idx'] <= as_of_idx 过滤) 跟 v4 内部传的部分历史不同. v6 拿太多 sub_events, 触发 score_M 跳变, 误判 Markup.
3. **as_of_idx 索引**: v6 直调用 df 的 0-based idx, v4 用 ctx.kline 的日期索引. 两边 K 线长度不同 (v4 1520 根, v6 之前用 _load_all_klines(limit=250) 只 250 根) 导致 MA200 计算基准不同.

**正确做法 (回退 v4 路径):**
```python
ctx = DataStore.get_ctx(code, kline_only=True)
all_dates = [k["trade_date"].replace("-", "")[:8] for k in ctx.kline]
dates = all_dates[-480:]  # 跟 /t-analyze 同源
engine = AnalysisEngine(strategies=[WyckoffStrategy])
history = engine.analyze_history(ctx, dates)
rows = compute_factor_history(ctx, lookback=lookback + 10, history=history)
stage = row["wyckoff_daily"]  # 跟 /t-analyze 详报 100% 一致
```

**性能:** 5812 × 0.07s = 7 分钟 (单进程顺序, 不能 ThreadPool - duckdb 锁死).

**v6 "快"路径 (--mode fast, 默认不用):**
- 1 次 SQL 全市场 K 线 (1.04s)
- 每只 1 次 scan_sub_events 全段扫 (as_of_idx=None) + 缓存
- 6 次 WyckoffStageFactor.compute 不传 precomputed, as_of_idx 不同, 每次重扫 sub_events
- 性能: 5812 × 0.1s = 10 分钟 (实际比 v4 慢, 但不漏报)
- 不准: stage 跟 v4 漂移 30%+, 漏报中途回 A 再转 M 的票

**apply when:** 任何批量扫威科夫阶段的脚本, 不要图快直接调 WyckoffStageFactor.compute(). 必须走 AnalysisEngine + compute_factor_history 链路 (memory 里 v1 反例, 这次的 v6 直调是 v2 反例).

### /t-wyckoff-a2m v8: scan_sub_events 全段扫是物理下界瓶颈 (2026-10-16 固化)
Type: fact
> **摘要:** 再优化也快不过它, 优化前先看这条

**实测 (580 票 / 5812 推算):**
- 单只 ~75ms (arrs 13ms + scan_sub_events 50ms + wyckoff_judge × 6 = 0.08ms)
- 5812 票 ~5.3 分钟 单进程
- ThreadPool 1/4/8 worker 实测 32s/32s/33s —— **0 加速**
- **物理下界**: scan_sub_events 内部跑 9 detector, pandas/numpy 计算 GIL 占满

**为什么 v6 报 25s 错了:**
- v6 当时只测了"用 arrs 预算走 WyckoffStageFactor.compute(),但漏报 30% (000301 案例)"
- 误把"compute 用 arrs 不重算"当作 25s 的来源,实际 scan_sub_events 占 67% 时间
- v7 回退 v4 路径重测, 7 分钟 → 5.3 分钟 (v8)

**已确认的实情:**
- _judge_full 跟 wyckoff_judge 末端数值 100% 一致 (实测 5 票 5 周期全等)
- _judge_full 已删 (2026-10-16), 唯一入口 wyckoff_judge
- v8 直调 wyckoff_judge + arrs 预算 (分析引擎代码链路跟以前一样, 只是跳过了 history 重新算)

**想真到 30s 必须动:**
- A. 加缓存层 (每天首次 5 分钟落 parquet, 后续秒级读) + staleness 跟 K 线同步
- B. 删 detector 几个冷门 (tr_pullback / compression), loss 风险用户不接受
- C. 默认 --watchlist-only, 全市场加 --force-all-market 警告

**apply when:** 任何 /t-wyckoff-a2m 性能优化/加快提议. 不要再说"用 ThreadPool 加速 30s",已实测 0 加速. 不要再试"把 scan_sub_events 用 numpy 向量化", 工程量大且 GIL 仍占.

### /t-wyckoff-a2m 过滤链收紧 (2026-10-28 落地)
Type: rule
> **摘要:** ST/PE/质量/杠杆各档阈值 + 实测命中数 (调参时对着看)
> ⚠️ **2026-11-12 已作废**: 下面的 PE/质量/杠杆 五闸口径**整档作废**, 改用**行业内市值分位**分档。
> 详见本文末尾「分档口径换市值 (2026-11-12)」一节。本节留作历史记录 + 阈值分布数据。

**最终默认过滤链 (5 步, 全部 1 次 SQL/步, 0 网络):**
| 步 | 过滤 | 默认 | 剩余 (实测) |
|---|---|---|---|
| 0 | 原始候选 | — | 5816 |
| 1 | `exclude-st` | 开 | 5619 |
| 2 | `exclude-pe` | **40** (原 80) | 3659 |
| 3 | `with-quality basic` (营收yoy>5 + 净利yoy>5) + `min-roe 5` + `min-gross-margin 20` | basic/5/20 | 311 |
| 4 | `max-net-debt-ratio` 净负债/市值 | **0.5** | 299 |
| 5 | V12 严判 | lookback=5 | **5 命中** (9s) |

**flag 清单** (`tools/batch/wyckoff_a2m_scan.py`):
- `--exclude-pe` 默认 **40** (原 80)
- `--min-growth` 默认 None → 用档位门槛; basic 档门槛 **5** (原 0, 试过 10 太严)
- `--min-roe` 默认 **5.0** (0=不限)
- `--min-gross-margin` 默认 **20.0** (0=不限)
- `--max-net-debt-ratio` 默认 **0.5** (0=不限)
- 回退旧默认: `--exclude-pe 80 --min-growth 0 --min-roe 0 --min-gross-margin 0 --max-net-debt-ratio 0`

**阈值依据 (全市场分布, 2026-10-28 实测):**
- PE: 中位 38.3 / P25 20.7 / P75 85.4 / P90 189
- ROE: 中位 **2.29** / P25 0.06 / P75 4.89 / P90 8.22
- 毛利率: 中位 24.28 / P25 14.95 / P75 36.96 / P90 54.02
- 净负债/市值: 中位 -0.00 / P75 0.14 / P90 0.48

**门槛调参轨迹 (重要):**
- basic 档 yoy 0 → 10 → **5**: 0 会放进低基数假增长 (创维数字 yoy +202% 但 ROE 2.5%);
  10 又误伤基蛋生物 (营收 yoy 8.3% 但净利 yoy +69.4% / 毛利 69.1% / PE 10.5 — 差 1.7pct 就被砍);
  折中到 5 后基蛋生物 + 军信股份都回来
- 最终 5 只: 300832 新产业 / 301101 明月镜片 / 603387 基蛋生物 / 688410 山外山 / 301109 军信股份
  (全部 PE 15-38 / ROE 5.3-9.6% / 毛利 55-81% / 杠杆<0.2)

**⚠️ 顺带修的语义 bug:** `financials.grossprofit_margin` 是**毛利率水平值 (绝对 %)**, 不是毛利率同比增速.
旧代码把 quality 档位门槛 (0/10/20) 直接传给它 → "strong=10" 实际是 "毛利率 > 10%" 而非旧文档写的 "毛利率增速 > 10%".
financials 表**没有**毛利率 yoy 字段. 现已在 `_filter_by_quality` docstring 澄清, `gm_min` 与 `gm_abs_min` 都作用在同一列取更严者.

**⚠️ argparse help 里的 `%` 必须转义成 `%%`**: 否则 `python -m tools.batch.wyckoff_a2m_scan --help` 直接崩
(ValueError: unsupported format character ')' (0x29) at index 219). 我踩过一次 — help 文本里写 "绝对%)" 就炸.

**apply when:** 任何调 `/t-wyckoff-a2m` 过滤条件时; 分析脚本 `tools/batch/analyze_a2m_filters.py` 可跑全市场漏斗模拟 (不跑 A→M 判定).

### A→M 判定必须用生产函数跑, 不能信历史 md 里的 A2M_STATUS 标记 (2026-11-02)
Type: rule
> **摘要:** 不能信历史 md 里的 A2M_STATUS 标记 —— 那是上次扫描时打的

**权威来源:** `tools.batch.wyckoff_a2m_scan._process_one(code, df)` — 0 网络, 走生产算法。

**踩坑:** `docs/wyckoff-a2m/analyze-*.md` 里的 `<!-- A2M_STATUS hit/stale -->` 标记是**上一次扫描时**打的,
不是最新状态。11-02 重跑 `wyckoff_a2m_scan --no-full-report --write-md` 后, 军信股份 301109 从 `hit` 翻成 `stale`
(M 占比 12.5% >= 10%), 安井食品 603345 从 `hit` 翻成 `stale`。

**判定门槛 (V13 严判, `_process_one`):**
1. 最后 1 根 K 线 stage == 'Markup' (必须)
2. 最近 40 根里 Markup 占比 < 10% (允许 ≤ 3 根) —— 排除"之前 M → 转 A → 再转 M"假反弹
3. 单日涨跌幅 > 20% 跳过 (除权/复牌)

**被拒时怎么拿到原因:** `_process_one` 返 `None` 时要自己复算 stages + m_ratio 才能知道是卡在 2 还是 3。
实测 11 只持仓的 M 占比: 永兴 30.0% / 美亚 27.5% / 海康 20.0%(且 stage=Accumulation) / 明月 17.5% /
青岛 15.0% / 军信 12.5% / 东方电缆 12.5%(stage=Accumulation) / 基蛋 10.0%(stage=?)。

**apply when:** 任何"A→M 命中了哪些票"的结论。跑完扫描必须重新读 md 里的标记, 或直接调 `_process_one`。

### ETF A→M: 去重必须用收益率相关性, 纯 benchmark 字符串匹配会漏 (2026-11-05)
Type: rule
> **摘要:** 元数据 (benchmark/名称) 不可信 —— 用**价格序列相关性**判同指数, 阈值要有实测断层依据

**背景:** `/t-etf-wyckoff-a2m` 扫全市场 ETF, 同一跟踪指数有几十个代码 (中证A500 40 个 / 沪深300 30 个),
全列出来等于把同一个机会报 N 遍。

**踩坑 1 — benchmark 写法不统一, 字符串匹配抓不全:**
源数据里同一个指数有多种写法:
- 512690 鹏华中证酒ETF → `中证酒指数收益率×100%`
- 160632 鹏华中证酒指数(LOF) → `中证酒指数收益率×95%+商业银行活期存款利率(税后)×5%`
- 161725 招商中证白酒指数-A → `中证白酒指数收益率×95%+金融机构人民币活期存款基准利率(税后)×5%`

**三只是同一个指数** (实测 60 日日收益率相关度 0.970~0.982), 但字符串完全不同 → 纯 benchmark 分组会漏合并。
→ 归一化要**拆出复合基准里权重最大的指数成分**, 且**再加一层相关性判定**。

**踩坑 2 — 相关度阈值怎么定 (别拍脑袋):**
11 只命中全 55 对实测: ≥0.95 命中 4 对 (全是真重复), 第 5 名掉到 0.885 (中证主要消费 ~ 中证酒, 不同指数),
第 12 名之后最高只有 0.67 → **0.95 分离干净**, 有明确断层可以站住。

**最终方案 (两级并查集):**
1. 归一化 benchmark 相同 → 合并
2. 60 日收益率相关性 ≥ 0.95 → 合并 (抓写法不一致)
3. 每组留**流动性最好**的当代表 (最近 20 日日均成交额最大, 同额比 K 线根数)
4. 被合并的代码**已有详报改标 `merged`**, 别留着"命中"标记误导

**apply when:** 任何"同一标的多个代码"的去重场景。benchmark / 标的名称这类**元数据不可信**,
**用价格序列相关性做最终判据** —— 元数据只是候选, 相关性才是事实。

### ETF 详报: report 的 sector 参数要显式传 (2026-11-05)
Type: fact
> **摘要:** `render_report` 的 sector 默认恒 "—", ETF 要显式传跟踪指数

`render_report(data, sector="—")` 的 sector 默认恒为 "—" —— **全仓库没人传过**, 所以股票版详报的「板块」行一直是 "—"。
ETF 没有"行业"概念, 但有**跟踪指数**, 拿它当板块最有信息量。
→ `t_analyze_one.process_one()` 加了可选 `sector` 参数 (默认 None = 保持 "—", 存量报告零影响),
ETF 扫描器传跟踪指数进去。

**连带修的:** `DataStore.get_ctx()` 之前对 ETF 返回空 name → ETF 详报标题是 `# 512800 — | 2026-11-04`。
加了 ETF 兜底 (name 取 etf_basic, industry 取 benchmark), 标题变成 `# 512800 华宝中证银行ETF | 2026-11-04`。

**apply when:** 报告里任何"从 ctx 拿的字段"为空时, 先查 DataStore 有没有对应的兜底源, 而不是改渲染层。

### watchlist note 决策铁律 (2026-09-24 固化)
Type: rule
> **摘要:** 持仓/加仓/清仓结论的写法铁律, 见对应章节

**铁律:** watchlist 里**不维护主观 note 字段**, 决策只用**当下的 K 线 + 业绩 + 资金面**, 不引用历史备忘.

**为什么:**
- note 是历史包袱 (上次复盘时点 + 当时的判断), 跟当下市场状态可能完全脱节
- 用户提问"买还是卖"时, LLM 翻 note 会制造**重复 + 矛盾** (note 说减仓, 但当下信号可能反转)
- 真实决策需要的是**实时数据 + 纪律位**, 不是考古

**操作:**
- watchlist.json 只保留 code/name/sector/list_type/tech_params 五种字段
- 不主动往 watchlist 加 notes 字段
- 引用 watchlist 时只看硬数据, 不看主观判断

**已发生:** 2026-09-24 清掉 mavis-quant-agent/config/watchlist.json 里 226 条 notes.

apply when: 任何引用 watchlist / 分析持仓股的场景

### ETF 候选池: 删手工白名单后要收敛到「数据源 + fund_type 过滤」 (2026-11-06)
Type: rule
> **摘要:** 手工维护的名单必然过期; 候选池口径要有单一真源, 两个扫描器不能各写各的

**背景:** `config/etf_whitelist.json` 是手工维护的 18 只 ETF 名单 (光伏/芯片/半导体/军工…),
两个 ETF 扫描器口径还不一致:
- `etf_wyckoff_a2m_scan.py` 自己定义 `EXCLUDE_FUND_TYPES` + 自己过滤
- `etf_macd_scan.py` 读那个白名单

> 2026-11-06: `etf_macd_scan.py` 整族下线, 本条现在只剩 `etf_wyckoff_a2m_scan.py` 一个消费者,
> 但"候选池口径要有单一真源"这条铁律不变 —— 以后再加 ETF 扫描器, 从 `etf_universe.py` 取。

**铁律:** ETF 扫描器的候选池 = **DataStore.get_etf_basic() 全表 + fund_type 过滤**, 口径写在
`tools/batch/etf_universe.py` 一个地方, 所有扫描器从那儿取。

**为什么:**
- 手工名单会过期, 且**没人记得更新** —— 白名单里的票跟实际想看的完全脱节
- 两个扫描器都自称"扫全市场 ETF", 口径却对不上号 → 命中数没法横向比较
- ETF 唯一有效的过滤就是 **fund_type** (没有 PE/ROE/毛利率/退市标记):
  排除 `债券型 / 货币型 / REITs / 其他`, 实测 2252 → 1992 只

**删白名单的连带动作 (漏一个就静默跳过):**
1. `safe_fs.PROTECTED_PATHS` 里的保护项要先摘掉, 否则 `safe_delete` 直接拒绝
2. 扫描器默认值要换成数据源, 不能留"读不到就跳过"的口径 (否则扫描**静默**变成 0 只)
3. `sync.py` docstring 里描述白名单的那行也要改 (SKILL.md/代码/文档三处一致)

**apply when:** 任何"扫全市场"型扫描器。候选池一律从 DataStore 取, 不维护手工名单。

### 全市场扫描器: 两段式 (批量预筛 + 只对命中深扫) (2026-11-06)
Type: rule
> **摘要:** 别对 2000 只逐只跑完整分析 —— 先用批量指标预筛, 只对命中跑深扫

**实测 (ETF MACD 扫描, 1992 只候选; 该扫描器 2026-11-06 已下线, 数据留作基线):**

| 做法 | 耗时 |
|---|---|
| 逐只跑完整分析 (AnalysisEngine.analyze_history + 因子历史) | **~16 分钟** |
| 段 1 批量预筛 (1 次 SQL 读 K 线 0.8s + `compute_indicators` 0.0008s/只) | 1.5s |
| 段 2 只对命中跑深扫 (命中 200 → 同指数合并后 72 只, 4 worker) | ~7s |
| **全流程** | **~10s** |

**要点:**
- 预筛指标要用**跟正式分析同一个函数** (`compute_indicators`), 别自己写 EMA/RSI (口径会漂)
- 预筛的 K 线窗口要跟深扫**完全一致** (`lookback` 一样的根数), 否则指标值对不上
- 深扫只对命中跑 —— 命中集通常只占候选池 5~10%

**apply when:** 任何候选池 > 500 的扫描器。先量一下"逐只深扫"的耗时, 超过 2 分钟就该拆两段。

### ETF 扫描: 命中后必须按跟踪指数去重 (2026-11-06)
Type: rule
> **摘要:** 同一指数的 ETF 命中会重复 4~6 只, 不去重出的一堆 md 是同一份技术面

**实测:** 200 只命中 → 同指数合并后 **72 个不同标的** (34 组重复, 合并掉 128 只)。
典型: 中证银行 15 只、中证红利低波 6 只、800 自由现金流 6 只、中药 6 只、主要消费 5 只。

> 2026-11-06: ETF MACD 扫描器已下线; 这条规则现在由 `etf_wyckoff_a2m_scan.py` 落地执行。

**铁律:** 复用 A→M 那套两级并查集口径 (`tools/batch/etf_universe.group_by_tracked_index`):
① 归一化 benchmark 相同 ② 60 日收益率相关性 ≥ 0.95; 每组留流动性最好的代表。

**为什么:** 不去重的话, 报告目录里 33 份 md 有 15 份是同一个银行指数, 汇总表也全是重复行 ——
用户看到的"命中数"是假的 (200 ≠ 200 个机会)。

**apply when:** 任何"同一标的多个代码"的 ETF 场景。去重口径只有一处, 别在第二个扫描器里重写一遍。

### 口径一致性验证: 预筛值必须跟深扫值逐只比对 (2026-11-06)
Type: rule
> **摘要:** 改动扫描器口径后, 拿预筛结果跟正式分析结果逐只 diff, 不能只看"跑通了"

**做法:** 预筛算出的 `rsi6 / macd_dif / macd_dea / 信号分类` 跟深扫最后一根因子历史行
的值逐只比对 (容差: RSI 0.05 / DIF 0.002)。

**本次实测:** 72 只代表**零漂移** (信号分类全一致, 指标全在容差内); 唯一差异是 4 只次新 ETF
历史不足 200 根 (117/37/134/139 行) —— 属正常, 不是口径问题。

**顺带固化:** 因子历史回看根数走真源 `factor_history_lookback(code)` (ETF 200 / 股票 120),
别在扫描器里再写死一个数。

**apply when:** 任何"两段式扫描"或"预筛 + 深算"的改动。上线前跑一次逐只 diff。

### 扫描器取数: 别用「全局最新那一天」, 要用「每股最新」 (2026-11-05)
Type: rule
> **摘要:** Tushare 的估值数据当天陆续发布 —— 全局 MAX(trade_date) 在半拉日会漏检一大半, 静默出错

**背景:** 2026-11-05 收盘后 sync, `stk_factor` 当天只发布 **2387 / 5572 只**
(sync 自己识别成"半拉, 不标 done, 下次补" —— 这一层是对的)。
问题出在**下游扫描器**: `wyckoff_a2m_scan.py` 的杠杆闸 SQL 写的是
`WHERE trade_date = (SELECT MAX(trade_date) FROM ...)` → 只查那 2387 只 →
另外 3185 只 JOIN 不上 → **杠杆闸根本没检查它们**。

**实测后果:**
- 全市场高杠杆票 (净负债/市值 > 0.5): 旧写法判出 **219** 只, 应判 **525** 只 (**漏 306, 零反向**)
- 抽查漏掉的: 600340 杠杆 **30.4 倍** (净负债 1372 亿 / 市值 45 亿)、600325 19.9 倍、600376 13.1 倍
- 命中集从 452 → 548 票 (池子变大), A→M 命中 12 → 19 只

**铁律:** 要"每只票的最新估值" → `ROW_NUMBER() OVER (PARTITION BY ts_code ORDER BY trade_date DESC) = 1`,
**不要** `WHERE trade_date = (SELECT MAX(trade_date) ...)`。
半拉日下两者差 3191 只; 数据完整时只差 6 只 (当天停牌但有旧值的票, 方向是"更多票被正确检查")。

**同文件已有先例**: `_filter_by_pe` 早在 2026-11-03 就因为同一个 bug 改成了 per-code latest
(见该函数 docstring)。**修一处要 grep 全部同类写法** —— 这次又剩 2 处没跟上。

**配套: 财务季也别硬编码.** `quarter_utils.py` 的铁律写死"业务运行时永远不要硬编码 2026Q2"。
本文件原来把 financials 写死 2026Q2+2025Q4 → 等 2026Q3 落盘后过滤链落后一季。
改成动态取 (最新季 + 上一季兜底) 后:
- 8 只票恢复进池 (健帆生物/西藏药业/威高血净/国茂股份/翱捷科技/天德钰/西高院/联赢激光)
  —— 累计口径下 Q3 比 H1 宽 + ROE 累计上升
- **605338 巴比食品被剔出** (前三季营收 -0.44%, H1 还是 +2.03%) —— 跟"营收已转负"的判断一致

**apply when:** 任何读 stk_factor / daily_basic / financials 的扫描器。
先问: **我取的是"全局最新日"还是"每股最新"?** 前者在上游当天陆续发布时必然漏检。

**同场修掉的 flag 兑现 bug: `--no-full-report` 完全失效.**
`wyckoff_a2m_scan.py` 打印的「本次运行生效条件」写着"详报 ❌ 不跑 (--no-full-report)",
但 step 2 的 refresh 分支只判 `if args.refresh:` , **不看 full_report**
→ 默认 (--refresh) 模式下这个 flag 一点用没有, 照跑 A/B/C 三类详报 (20 只 × ~2s)。
修法: `if args.refresh and args.full_report:`。
**apply when:** 打印的"生效条件"跟实际行为对不上 → 优先怀疑 flag 分支没判那个参数
(本项目铁律: SKILL.md 写的每个 flag 都必须在代码里兑现)。

---

## ⚡ 性能: 扫描阶段 104s → 15s (2026-11-10, mp.spawn 并行)

用户反馈 `/t-wyckoff-a2m` "有点慢" (原 193s = 扫描 104s + 详报 89s)。

### 定位 (先 profile, 别拍脑袋)

`cProfile` 5 只采样 → `_process_one` 66ms/只:
- `scan_sub_events` 占 **65%** (内部 9 个 detector 逐根 K 线 Python loop)
- `build_kline_features` 占 25%
→ **单只已无算法空间, 唯一杠杆是并行**。

### 修法 1: 扫描阶段 mp.spawn 并行 (`--scan-workers`, 默认 8)

⚠️ **原注释 "scan_sub_events GIL 锁死, ThreadPool 0 加速" 只对 ThreadPool 成立** ——
**mp.spawn 是新进程, GIL 管不着**。SKILL.md 里那句 "ThreadPool 无效" 被误读成 "多进程也没用"。

- worker 自己读 parquet (`scan_batch_worker`, 顶层函数才能 pickle)
- **不要把 DataFrame 传给子进程** (pickle 500 万行比重读 parquet 还慢)
- ⚠️ **不能用 fork** —— duckdb fork 后死锁

实测: 串行 104.2s → 8 进程 **15.2s (6.8x)**, 命中集合**逐只比对零差异** (standard 3 + loose 27)。

### 修法 2: per-code 函数别读全市场 (`DataStore.get_market_cap_near_dates`)

它按**一只票**查 4 个季末的市值, 却 `load_all_daily_basic()` 读**全市场 635 万行**再过滤。
每只票的详报都调一次 → 90 份详报 = 90 次全市场读 = 详报阶段最大单点耗时 (1.2s/只)。

修法: SQL 层 `WHERE ts_code = 'xxx'` (635 万行 → 该票 ~1500 行)。
实测 **1.2s → 10ms (100x)**, 4 个季末市值**值完全一致**。详报阶段 89s → **6s**。

**总耗时 193s → 21s (9x)**。

### ⛔ 小样本验证「窗口能不能砍」会骗人

先试「K 线 limit 2000 → 250」: 200 只采样下命中集合**完全一致**, 扫描快 8.4x。
**全市场 3607 只实测: limit=500 漏 3 多 2, limit=250 漏 3 多 5, 还有 10 只「同票但判定不同」**
(转变日 / M 占比都变了) → **砍窗口会改口径, 这条路封死**。

**教训: 性能优化里的「等价性验证」必须全市场跑**。
小样本只能用来**定位瓶颈** (profile), 不能用来**证明等价** (等价性)。
这跟「db schema 兼容性 5 只采样看不到真实效果」是同一个病根。

### ⛔ 单测别把实时值写死

`tests/unit/test_verify_tool.py::test_parse_real_scan_md` 原来断言 `hits == 31` ——
命中数是**实时值**, 每次扫描跑到新数据就变 (31→30), 测试当场红, 把 `tools.verify` 拖成红的。
修法: 只校验**结构自洽** (`strict + loose == hits`, `pool >= hits`, 代码是 6 位数字), 不校验具体数值。

**apply when:** 任何"这个 skill 有点慢"的反馈 (先 profile 再动手);
任何在单测里断言"扫描命中数 / 命中代码"的写法; 任何 per-code 函数里调全市场读的地方。

### 分档口径换市值: strict = 行业内市值分位 ≤ 10% (2026-11-12 用户定调)
Type: rule
> **摘要:** A→M 两档分档从「财务三闸」换成「行业地位」; 三个 bug 一起冒出来, 都是"改口径没改全"

**改了什么:** 原 `standard` 档 = PE≤60 + 营收/净利yoy>0 + ROE>5% + 毛利>20% + 净债<0.5 (五闸),
现 `strict` 档 = **行业内市值分位 ≤ 10%** (一项)。用户原话「现在的逻辑效果不好」——
财务三闸筛的是「便宜且干净」的票, 不是「行业地位靠前」的票, 跟 A→M 抄底行业龙头的初衷不对口。

**⚠️ 门槛从 10% 放宽到 30% (2026-11-12 当天, 用户定调):**
前 10% 在 34 只命中集里只剩 **2 只** —— 太严, 行业地位前 10% 基本只留超大票。
放宽到 **前 30%** → strict **8 只** / loose 26 只。

**⛔ 门槛改了, 两个目录的**留档**文件不会自动重分档:**
扫描器的「换档迁移」只处理**本次命中集**; 目录里那些"曾命中过、本次没命中"的留档文件
仍按旧门槛留在原目录 → 两个目录的票集合不再满足"strict = 市值分位 ≤ 门槛"。
实测: 改 30% 后 loose 目录里有 **27 份**其实 ≤30% (归属错位)。
→ 改门槛后必须**手动重整两个目录** (按新门槛重算分位 → 该挪的挪, 源文件走 safe_delete)。

**⚠️ 三个 10% 门槛别混:**
| 位置 | 含义 | 改它影响 |
|---|---|---|
| `wyckoff_a2m_scan.FILTER_TIERS["strict"]["industry_pos_pctile"]` | **A→M 分档** (strict/loose) | 本次改的这个 (10 → 30) |
| `industry_position.LEADER_TOP_PCTILE` | 个股报告 🏆行业地位 的 4 档判定 (双料/动能/存量/跟随者) | 报告里的判定文字, 不影响分档 |
| 「整理」目录时用的分档门槛 | 手工按市值分位重整两个目录 | 必须**跟着 FILTER_TIERS 走**, 否则两条规则打架 |

**为什么用市值分位:**

| 维度 | 市值分位 (新) | 涨幅分位 (被否) | 财务三闸 (作废) |
|---|---|---|---|
| 性质 | **静态** (窗口末日快照) | 动态, 对「刚启动」的票天然吃亏 | 财务质量, 与抄底时点无关 |
| 跟报告对齐 | 跟 🏆行业地位 **同口径同窗口** (120 交易日) | 不同源 | 不同源 |

**代价 (必须知道):**
- 小行业 (≤10 家) 第 1 名分位也 > 10% → **几乎不可能有票进 strict**
- 实测 34 只命中集: 旧 standard 4 只的行业位置**全是 follower** (分位 25%~73%),
  与新 strict 2 只**零重叠** —— 两套口径选出来的是完全不同的票, 不是同一集合的宽严

**⛔ 三个一起冒出来的 bug (换口径时全踩):**

1. **`thr["exclude_pe"]` KeyError** —— `_print_effective_conditions` 还在读已删的门槛 key,
   门槛字典一改就**启动即崩**。改 `FILTER_TIERS` 时必须 grep 全部读档位字典的地方。
2. **`r['miss']` 恒为空** —— 「差在哪」机制随财务三闸一起作废, 但 `_dir_of(r)` 还在用它决定详报落哪个目录
   → **loose 档的票全被写进 strict 目录** (静默错位, 不报错)。分档归属要改用**分档结果集合**判定。
3. **md 解析跟着漂** —— `tools/verify.py::parse_scan_md` 正则锁的是 `standard 档`,
   档位改名后 `d["standard"]` 恒为 `?` → verify 的 L3 静默失效 (不崩, 只是数字变成 "?")。

**批量改名的正确姿势:** `standard → strict` 是**跨文件**的 (扫描器 + verify 解析 + 单测 + SKILL.md + handbook),
`git grep -i standard` 一次列全再逐个改。只改扫描器不改 verify 解析 = 静默失效。

**apply when:** 任何要改 A→M 分档口径 / 改 `FILTER_TIERS` 的时候;
任何"改了门槛但 stdout 打印还是旧的"或"详报落错目录"的反馈。

**相关代码:**
- `tools/batch/wyckoff_a2m_scan.py::FILTER_TIERS` (档位字典, 唯一真源)
- `tools/analysis/industry_position.py::compute_industry_market_cap_ranks` (批量版, 一次 SQL 拿全部成员市值快照)
- `tests/unit/test_a2m_filter_tiers.py` (门槛值 + 已删 flag 不许复活, 双保险)

---

### 行业口径升到 L3 (三级): 0 网络请求, 但门槛不许跟着收 (2026-11-12 用户定调)
Type: rule
> **摘要:** 个股报告 🏆行业地位 + A→M 分档一起改 SW2021 **三级**行业;
> 归属信息本地现成 → **0 网络请求**; 门槛**维持 30%** (L3 行业更小, 收 10% 会整档塌)

**用户原话:** 「我需要股票显示 L3 的板块, 而且网络请求最少」

**核心认知 —— 显示 L3 ≠ 拉 L3 指数 K 线:**
| 要的东西 | 数据源 | 网络成本 |
|---|---|---|
| 显示「这票属于哪个 L3 板块」 | `industry_member.parquet` 现成带 `l3_code`/`l3_name` | **0** |
| L3 行业**自己的**威科夫 stage | 需 L3 指数 K 线 (本地只有 125 个 L2, 全是 801xxx) | 200~250 请求 |

→ 「显示 L3 板块」这个需求**本身不该付任何网络代价**; 真要 L3 行业 stage 是**另一件事**, 别混。

**⚠️ 口径必须三处同层级 (不然两处数字对不上):**
个股报告 🏆行业地位 + A→M strict/loose 分档 → 一起改 L3。
违反 CLAUDE.md「跟报告 🏆行业地位 同口径同窗口」这条原则 = 分档门槛算在一套行业上、报告显示另一套。

**⚠️ 门槛维持 30%, 不能收 10% (实测 12 只命中票):**
| 门槛 | L2 口径 strict | L3 口径 strict | L3 里整档出局的行业 |
|---|---|---|---|
| ≤10% | 2 只 | **1 只** | **151/337 (45%)** |
| ≤30% | 6 只 | **5 只** | 39/337 (12%) |

L3 行业**更小** (成分股 < 10 只的行业, 第 1 名分位都 > 10%) → 10% 门槛下 45% 的 L3
一只都进不了 strict。**L3 口径并不比 L2 松**, 换层级 ≠ 自动更严/更松。

**⛔ 三处不许跟着改 (改了会出事):**
1. **`stock_basic.industry` 全局列** → Magic 行业黑名单闸门按 **L2** 判定, 换 L3 闸门失效。
   只在扫描器的**局部 helper** (`load_stock_basic`) 内覆盖成 L3。
2. **`val["industry"]` 数据源** → 同上 (闸门读它), 只在渲染层**显示**时换成 L3 链。
3. ~~**因子历史「行业威科夫」列** → 那个 cache 只有 125 个 **L2** 行业~~
   → **2026-11-12 当天用户追加要求「行业威科夫也要三级的」, 已改 L3**。
   做法见下面「行业威科夫列改 L3」那一条 —— **关键: 先有数据, 再改显示层**。

**📌 行业威科夫列改 L3 (2026-11-12 当天追加):**
用户原话: 「行业威科夫(日/周,二级), 这个是二级还是三级呀, 我要显示三级的」。

⛔ **显示层改成 L3 之前, 必须先把 L3 指数 K 线拉下来** ——
本地的行业威科夫 cache 只有 125 个 **L2** 行业 (全是 801xxx), L3 (85xxx) 零行。
只改显示层 → **整列变「—」** (2026-11-12 实测: 112 份 a2m 详报里 7 份整列空)。

正确顺序: ① sync 拉 L3 指数 K 线 (按需, 139 个 L3) → ② cache 补算 L3 → ③ 改显示层 + 列头改「,三级」。
2026-11-12 实测: 139 个 L3 拉到 → cache 252 个行业 / 426,453 行 → 363 份 md 重刷 (旧列头 0 残留)。

**⚠️ 按需范围的定义要含「a2m 留档」:** 只按 watchlist 算 (75 个 L3) → a2m 留档票的 L3 没数据
→ 那 7 份详报整列「—」。范围必须 = **watchlist 全部票 + docs/ 下已有个股报告的票**。

**⚠️ 12 个 L3 申万根本没发指数日线** (单拉返空, 跟 L2 那 9 个同类) →
受影响 7 只票 (阳光电源/中国中免/金钼股份/日出东方/明月镜片/南华生物/科创50)
的该列整列「—」, 是**数据源限制**, 不是拉法问题。

**⛔ 文件末尾的旧定义会静默覆盖新定义:** 改 `industry_position.py` 时, 文件末尾若还留着
旧的 `_lookup_industry` / `_industry_members` (同名不同签名), Python 取**最后定义** →
新参数被静默吞掉, 不报错。改完 grep 一遍同名函数。

**官方 L3 = 346 个 vs 本地成分表 337 个:** 差 9 个是**空壳** (有分类无成分股)。
「L3 行业数量」别照抄官方数, 本地能用的只有 337。

**apply when:** 任何要改行业层级口径 (L2/L3) 的场合; 任何「显示 X 层级板块」的需求
—— 先分清「归属信息」还是「该层级的指数行情」, 前者 0 网络, 后者要算请求数。

**相关代码:**
- `tools/analysis/industry_position.py::INDUSTRY_LEVEL` (层级唯一真源, 默认 "L3")
- `tools/storage/store.py::get_industry_members_by_l3` / `get_industry_member_map(level)` / `get_industry_name_map(level)`
- `tools/render/report_renderer.py::render_report` (板块行) / `_section_industry_position` (行业链)

---

### 分档口径换名次: strict = 行业内市值**名次** ≤ 3 (2026-11-13 用户定调)
Type: rule
> **摘要:** strict 档从「市值**分位** ≤ 30%」改成「市值**名次** ≤ 3」(行业市值前三名)。
> 分位是相对口径, 门槛含义随行业规模漂移; 名次是绝对口径, 门槛含义稳定。

**为什么换** (用户原话: 「strict 只看行业前三名」):

| | 分位口径 (旧) | 名次口径 (新) |
|---|---|---|
| 定义 | 行业内市值分位 ≤ N% | 行业内市值名次 ≤ N |
| 5 家行业, 30% | ≈ 前 1-2 名 | 前 3 名 (= 几乎全进) |
| 21 家行业, 30% | ≈ 前 6-7 名 | 前 3 名 |
| 门槛含义 | **随行业规模漂移** | 稳定 |
| 12 只命中实测 | strict 8 只 | **strict 3 只** |

**两套口径互斥** (代码层强制, 不靠"先判谁"隐式决定):
`--industry-pos-pctile` 显式传入 → 名次门槛归 0; `--industry-pos-rank` 显式传入 → 分位归 0。
两个门槛同时生效 = 分档结果取决于判定顺序 = **没法复现**, 回归测试锁住。

**⛔ 死常量清理**: `industry_position.py::TIER_PCTILE = 30.0` 跟 `FILTER_TIERS` 重复定义,
**实际没有任何消费者** (只有自己那行定义) → 改口径时差点漏改。已删, 注释指向真源。
**门槛值只认 `FILTER_TIERS` 一处** —— 两处定义必然漂移。

**strict 目录「门槛清退」** (用户: 「下面不符合的就 移走」):
| 处境 | 处理 |
|---|---|
| 本次命中但落 loose (换档) | 旧副本移回收站 (原有「换档迁移」逻辑) |
| 本次没命中 + **名次已超门槛** | **移走** (回收站, 可恢复) |
| 本次没命中 + 名次仍在前 N | **保留留档** (仍符合门槛, 只是这次没启动, 复盘素材) |

⚠️ 清退**只动 strict 目录**, 且**只清名次超门槛的** —— 不动「仍在前 N 但本次没命中」的留档票。
实测: strict 目录 54 份 → 清退 29 份 → 剩 26 份 (3 只本次命中 + 23 只仍在前 3 名)。

**apply when:** 任何改分档门槛的需求; 任何「目录里留了不符合新口径的旧档」要清理的场合。

**相关代码:**
- `tools/batch/wyckoff_a2m_scan.py::FILTER_TIERS` (门槛唯一真源) + `--industry-pos-rank`
- `tools/batch/wyckoff_a2m_scan.py` (expel_codes 清退段)
- `tests/unit/test_a2m_filter_tiers.py` (阈值 + 互斥回归测试)

---

### strict 门槛加流通市值: 总市值前三 **且** 流通市值前三 (2026-11-16 用户定调)
Type: rule
> **摘要:** 「流通市值也要前三才行」= 两个口径都要 ≤ 3 (不是把总市值换成流通市值)。
> 命中集当天没变 (10 只 strict), 但规则变严 —— 全市场有 96 只「总市值前三但流通市值不前三」被挡。

**为什么加这道**: 总市值第一但流通盘小 (国有大行 / 大额限售股) 的票不是真龙头。
- 601939 国有大型银行Ⅲ: 总市值 1/6, 流通市值 **6/6** → 挡掉
- 688235 化学制剂: 总市值 1/111, 流通市值 **8/111** → 挡掉

**实现**:
| 层 | 改动 |
|---|---|
| 排名 | `industry_position.compute_industry_market_cap_ranks` 多返 `circulating_value_rank` (按 `circ_mv` 降序, 缺流通市值的票名次 = None) |
| 判定 | `wyckoff_a2m_scan._is_industry_leader()` —— 总市值名次 ≤ N **且** 流通市值名次 ≤ N, 缺任一名次 → 判定不了 → 不算 strict |
| 清退 | strict 目录的「门槛清退」也用同一函数 (否则旧档按老口径留着) |
| 展示 | 命中清单「行业位置」列改成 `总市值 3/15 (前20.0%) · 流通 2/15` |

**⚠️ 顺带修的 md 落盘 bug**: 「## 门槛清退」那段 append 到 lines 的时机在**落盘之后** → 移走了哪几只
从来查不到 (实测 3 只留档票被移走, md 里零痕迹)。现在清退后重写一次 md。

**⛔ 通用教训**:
1. **门槛写进 md 的内容, 要检查落盘时机** —— append 到内存列表 ≠ 写进文件。
   自查: 「这次运行发生了什么」在产物里能不能查到?
2. **口径加严后先量影响面** —— 本次 96 只 (全市场) 会被挡, 命中集 0 变化 → 说明是「加固」不是「换池」。

**apply when:** 改 strict/loose 分档门槛; 改「行业地位」类排名口径。

**相关代码:**
- `tools/analysis/industry_position.py::compute_industry_market_cap_ranks` (双排名)
- `tools/batch/wyckoff_a2m_scan.py::_is_industry_leader` (双门槛判定) + `FILTER_TIERS`
- `tests/unit/test_a2m_filter_tiers.py` (双门槛回归测试)

---

### md 留档表幻影行: 清退的票仍显示在「历史留档」里 (2026-11-16)

**现象**: `docs/wyckoff-a2m.md` 的「历史留档」表列了 600776 / 603606, 但
`docs/wyckoff-a2m/` 目录里**根本没有这两个文件** —— md 与目录不一致。

**根因**: 清退 (`expel_codes`) 在 md 落盘**之前**就算好了, 但留档表的过滤
只减了命中集, **没减清退集**:

```python
std_stale = sorted(c for c in existing
                   if c not in strict_hit_codes and c not in loose_hit_codes)
                    # ↑ 少了 `and c not in expel_codes`
```

→ 被移回收站的票, 名字还留在 md 里。

**修法**: `std_stale` 加 `and c not in expel_codes` (清退名单另有「## 门槛清退」
段, 信息不丢)。**loose 目录不涉及清退, 不动**。

**⛔ 通用教训**:
1. **md 里「这次运行做了什么」和「目录现在有什么」必须对得上** —— 一份产物里
   两个事实来源 (md 表格 vs 文件系统) 都要能被同一次运行解释。
2. **「移走」类操作要同时出现在两个地方**: 动作清单 (清退段) 和**状态清单**
   (留档表) —— 后者要显式排除前者, 否则就是幻影行。
3. **自查手法**: 造一只「一定会被清退」的票放进目录 (002379: 总市值 1/30,
   流通市值 8/30), 跑扫描 → 看它在 md 里的段位, 而不是只看文件在不在。

**相关代码:**
- `tools/batch/wyckoff_a2m_scan.py::std_stale` (留档表过滤)

---

### ⚠️ 阈值试验会污染生产档案目录 (2026-11-16)

**事故**: 做「MA50 容差 0.85 vs 0.90」试验时, 试验扫描**没加**
`--no-full-report` → 扫描照常生成详报 → 把 3 只「只在 0.85 下才命中」的票
(002557 / 600600 / 600970) 的详报写进了**生产目录** `docs/wyckoff-a2m/`。
容差回退 0.90 后这 3 只不再是命中, 但文件已存在 + 市值门槛仍达标 → 按
「名次超门槛才移走」的规则留下当留档 → **目录里混进了从没有过 M 的票**。

**识别方法**: `stat -f '%SB' file.md` 看**创建时间** —— 生产目录里创建时间
跟实验批次同秒的文件 = 试验残留。

**⛔ 通用教训**:
1. **任何阈值/口径试验必须带 `--no-full-report`** —— 试验只读, 不写生产产物。
   (`--no-full-report` 在 md 落盘**之后**才短路, 所以 md 会照常重写, 详报不生成。)
2. **「目录里有文件」≠「命中过」** —— 留档池只保证「历史上生成过文件」, 不保证
   「在生产口径下命中过」。回答「这只怎么选中的」要先分清三件事:
   本次命中集 / 历史留档集 / 试验残留。
3. **口径定案后要清残留** —— 试验用过的临时阈值留下的产物, 要按「生产口径下
   从未命中过」逐只核对后清掉 (走回收站, 可恢复)。

**相关代码:**
- `tools/batch/wyckoff_a2m_scan.py` (`--no-full-report` 短路点在 md 落盘之后)

---

### ⚠️ `--no-write-md` flag 失效: 转换在写盘之后 (2026-11-23 修)

**症状**: 传 `--no-write-md` 跑只读对比扫描, 生产 `docs/wyckoff-a2m.md` **照常被重写**
(mtime 变了), 但终端还打印「📄 落盘: ...」。

**根因** (顺序错): `args.no_write_md` → `args.write_md = False` 的转换在**写盘之后**:
```
out_path = Path(args.output)
if args.write_md:          # ← 这里读的是还没被转换的 True
    out_path.write_text(...)
...
if args.no_write_md:       # ← 转换写晚了, 上面已经落盘了
    args.write_md = False
```
跟「`--no-full-report` 短路点在 md 落盘之后」是**同一类顺序问题** —— flag 声明了,
但生效时机晚于它想拦截的动作。

**修法**: 转换提到写盘之前 (`args.no_write_md` → `args.write_md = False` 移到
`if args.write_md:` 上面)。`--no-full-report` 同理 (它现在也在写盘之后, 但影响的是
详报生成, 不污染 md, 保持现状)。

**⛔ 通用教训**:
- **只读 flag 必须在产生副作用之前短路** —— 否则「试验只读」是假的, 会静默污染生产产物。
- **改 flag 逻辑后要实测验证**: 跑一次 `--no-write-md`, 确认 (a) 目标文件不存在,
  (b) 生产 md 的 mtime 没变。**光看终端输出不够** (原来终端还会打印「📄 落盘」暴露了问题,
  但如果打印语句也一起改就会蒙过去)。

**相关代码:**
- `tools/batch/wyckoff_a2m_scan.py` (md 落盘段)

---

### ⚠️ 退市票混进 A→M 命中集: 「最后一根 K 线」不等于「现在的票」 (2026-11-18)

**事故**: 2026-11-18 跑 `/t-wyckoff-a2m`, 命中集里出现一只**代码当名字**的票
`603056` (名字空 / 行业空 / 财务整段缺 / lint 报「缺 12 列大表」)。查下来:
它的 K 线**冻结在 20260120** (10 个月没更新), 但 stage 判定照样过 —— 因为
**V13 只看「该票自己最后一根 K 线 stage == Markup」**。

**成因链**:
```
stock_basic 用 list_status="L" 只拉在市票
  → 退市票不在建档里
  → K 线增量 (候选池来自 daily parquet, 含退市票) 永远拉不到它
  → 最后一根 K 线冻结在退市日
  → V13 拿那根判 A→M → 混进命中集
```

**修法**: 公共前置加第 3 步 `exclude-stale` —— 该票最后一根 K 线距离
**全市场最新交易日**落后 > 20 个交易日 → 数据陈旧 → 剔除 (不进候选池)。

**门槛怎么定 (实测分布, 2026-11-18, 5819 只)**:
| 落后交易日 | 0 | 1 | 3 | 4 | 5 | 7 | 15 | 37 | 60+ |
|---|---|---|---|---|---|---|---|---|---|
| 只数 | 5573 | 3 | 1 | 2 | 1 | 1 | 1 | 3 | 230 |

lag ≤ 15 是**正常停牌**, ≥ 37 是**退市**, 中间是干净断层 → 门槛取 **20**。

**实测效果**: 候选池 3621 → 3394 (剔 227 只), 命中 25 → **24**,
**命中集 diff 只有 603056 一只消失**, 其余 24 只零变化 (门槛没误伤)。

**⛔ 通用教训**:
1. **「该票的最后一根 K 线」不等于「现在的行情」** —— 任何以"最后一根"为锚的
   判定 (当前 stage / 当前涨跌幅 / 当前市值), 都要先确认这根 K 线是**近期**的。
2. **退市票会一直躺在数据里** —— `stock_basic` 只拉在市票, 但 daily parquet
   是**全历史**; 候选池来自 daily → 退市票一直在池子里, 只是数据不再更新。
3. **命中集里出现"异常票" (名字空 / 行业空 / 财务缺) 就是数据有效性信号** ——
   这些不是渲染 bug, 是上游数据缺, 别去修渲染。

**相关代码:**
- `tools/batch/wyckoff_a2m_scan.py::_filter_stale_data` (落后天数判定)
- `tools/batch/wyckoff_a2m_scan.py::STALE_MAX_DAYS` (门槛 = 20)
- `tests/unit/test_a2m_data_freshness.py` (13 条)

---

### ⚠️ 命中表第一列「转变天数 T-N」是错的: 那是窗口位置索引 (2026-11-18)

**事故**: 命中表第一列写「转变天数」, 值是 `T-37` / `T-38` / `T-39`。
读成「37 天前 / 38 天前 / 39 天前」→ 会以为这些信号很旧; 实际上
`T-39` 才是**当天刚转 M** (最新), `T-37` 是 2 根前。**读反了。**

**真相**: `trans_idx` 是「**40 根判定窗口内的位置索引**」——
从右往左第一根 `!= Markup` 的位置。距今根数 = `39 - trans_idx`
(= `len(trans_stages) - 1 - trans_idx`, `trans_stages` 恒为 40 根)。

**修法**: 第一列改「**转变距今(根)**」, 值 `当日` / `2根前` / `1根前`;
排序改 `trans_idx` **降序** → 距今根数升序 → **当天刚启动的排最前**
(原来升序, 配旧表头读起来是"最旧在前", 实际 trans_idx 越大越新鲜)。

**⛔ 通用教训**:
1. **索引类字段别叫「天数」** —— 位置索引 (index) 和时间跨度 (days) 是两个东西,
   名字错了读的人会反向理解, 而且**理解错的方向恰好是"这个信号不新鲜"**。
2. **表格列名要和值同量纲** —— 值是 37/38/39 这种连号, 名字带「天数」就会
   被当天数读。
3. **排序方向要跟列名一起验** —— 改了列名必须重排, 否则顺序也跟着反。

**相关代码:**
- `tools/batch/wyckoff_a2m_scan.py::_hit_row` (列名 + 值 + 距今根数换算)
- `tools/batch/wyckoff_a2m_scan.py` (`hits.sort(key=lambda x: (-x['trans_idx'], ...))`)

---

### ⚠️ 空段渲染多带一个尾部换行 → 3 个连续空行 (2026-11-18)

**事故**: 报告「🏆 行业地位」段无数据时 (判不出行业位置), 段后出现
**3 个连续空行** → linter 报「渲染时空行未清理」。

**根因**: 该段的**空路径**返回 `"> ...\n"` (**带尾部换行**), 而正常路径走
`"\n".join(lines)` (**不带**)。段模板固定留 2 个换行 →
空路径 = 3 个连续空行 (linter 阈值 ≤3 刚好踩线), 正常路径 = 2 个。

**根因链的另一头**: 顺丰控股 (002352) 判不出行业位置, 是因为
`stk_factor` **20261117 是半拉日** (5496 只 vs 平日 5572), 顺丰当天没落数据,
而行业排名**硬取窗口末日的单点市值** → 判定不了。
⚠️ 这跟 skill 里已记的「stk_factor 半拉日」是**同一个坑换位置复发**
(那次是取全局 MAX(trade_date), 这次是行业排名取窗口末日单点)。

**修法**: 空路径去掉尾部 `\n` (2 个空行 = linter 允许)。

**⛔ 通用教训**:
1. **同一段的多个返回路径要保证尾部一致** —— 一条带 `\n` 一条不带, 拼进模板
   就会多出空行。
2. **linter 报的"渲染问题"可能源于数据缺失** —— 别只修渲染, 要顺着查数据
   为什么缺 (顺丰那次查出来是 stk_factor 半拉日)。

**相关代码:**
- `tools/render/report_renderer.py::_section_industry_position` (空路径去尾部 `\n`)

---

### 🟢 去掉 loose 档: 只留 strict 一档 (2026-12-03 用户定调)

**用户原话**: 「改一下, 把 loose 去掉, 不需要 loose」。

**为什么砍**: 2026-12-03 实测全市场 V13 命中 **183 只** (普涨行情, 创业板指 4 天 +16.1%,
科创50 +21.5% → 大量票被动从 A 推入 M)。分档后 **strict 27 只 / loose 156 只** ——
loose 占 85%, 意味着详报目录里 156 份是「命中了但不是行业龙头」的票, **选股区分度极低**。
A→M 这套规则的本意是「抄行业龙头的启动」, loose 档跟初衷不对口。

**改了什么** (代码 = 真源 `tools/batch/wyckoff_a2m_scan.py`):
| 项 | 改前 | 改后 |
|---|---|---|
| 档位 | strict + loose 两档 (`DEFAULT_TIER="both"`) | **只留 strict 一档** |
| `--tier` / `--loose-report-subdir` flag | 有 | **删** (传了不报错但静默失效 = 坑) |
| 详报目录 | `docs/wyckoff-a2m/` + `docs/wyckoff-a2m-loose/` | **只 `docs/wyckoff-a2m/`** |
| 命中但地位不达标 | 进 loose 档出详报 | **只报数**, 不出详报, 不进清单 |
| 旧 loose 目录 | — | 整体移到**回收站** (`safe_delete`, 可恢复) |
| md 漏斗 | strict / loose 两行 | `入选 (出详报)` + `行业地位不达标 (不出详报)` |

**连带要改的地方** (漏一个就红): `tools/verify.py::parse_scan_md` (抠 md 数字的 key 变了)
→ `tests/unit/test_verify_tool.py` (读真实 md, 格式变了直接 KeyError)
→ `tests/unit/test_a2m_filter_tiers.py` (契约测试反过来锁「loose 不许复活」)
→ `tools/storage/sync.py::_needed_l3_codes` (按需 L3 的 docs 子目录列表)
→ `.claude/skills/t-wyckoff-a2m/SKILL.md` (文档漂移 = 守门员第 3 项)。

**⛔ 通用教训**:
1. **回归测试锁的是「不许悄悄改」, 不是「不许用户改」** —— 代码里那句
   「有回归测试锁这个默认值, 改之前先问用户」, 指的是**用户没表态时**不许自己动。
   用户明确说了「去掉」→ 契约就解除了, 直接改 (本次 `DEFAULT_TIER` 常量 + 锁它的测试一起删)。
2. **砍档位是「降低产出」, 不是「放宽门槛」** —— 所以配套动作是
   *旧目录进回收站* (可恢复), 不是 `unlink` 直删; 命中但被筛掉的票**报数**保留可见性,
   别让它从漏斗里凭空消失 (用户要知道自己筛掉了多少)。
3. **删 flag 要连文档和调用方一起删** —— 留着 `--tier` 的话, 用户传 `--tier loose`
   会「不报错但静默失效」, 比直接报错更坑 (本项目的死 flag 铁律)。

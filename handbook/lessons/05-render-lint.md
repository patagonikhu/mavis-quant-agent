# 报告渲染 / linter / 文档一致性

> 本文件是 `handbook/project-lessons.md` 的主题分册 (05-render-lint.md)。
> 索引 (全 59 条一句话摘要) 见 [`handbook/lessons/README.md`](README.md)。
> 用法: **grep 查**, 不用通读 —— 提到具体话题先在这里搜关键词。

---


### markdown table header / sep 写死脱节 bug (2026-10-14 固化)
Type: rule
> **摘要:** 表格列数变了要**同步改表头 + 分隔行 + 行拼接 + 文档里的列数描述**四处

**铁律:** 任何 "|---|" + "---|" * N 写死 N 的模式 → N 必须从 header 动态算. 加列时 sep 必漏改 → GFM 表格不渲染.

**反例 (今天 KDJ 加 2 列):**
- header: 25 cell (KDJ/K/D/J + KDJ金叉)
- sep:    '|---|' + '---|' * 23 = 24 cell
- 差 1 cell, GFM 严格按 header cell == sep cell 判断, 否则**整张表不渲染**
- 用户报 "table 乱掉了" / "显示不是 table" 几次, 实际是 GFM 不渲染

**修法 (2026-10-14 已修):** `FACTOR_HISTORY_SEP = "|" + "---|" * (FACTOR_HISTORY_HEADER.count("|") - 1)`
- header 加列时 sep 自动跟随, 0 维护
- 静态扫描: `grep -n "'\-\-\-'" tools/render/*.py` 找写死 sep 模式

**apply when:** 任何 md 表格有 '|---|' + '---|' * N 模式. N 必须从 header.count("|") - 1 算. 验证: `awk -F'|' '{print NF-2}'` 跟 header cell 数对比.

**第 4 处: 文档里的列数 (2026-11-06 补)**
因子历史表 21 列 → 20 列时, 除 header + 行拼接外, **还有 12 处文档/注释写着旧列数**:
`SKILL.md` × 3 (t-factor-5y / _shared/analysis_framework / t-backtest)、`handbook/AGENT_MEMORY.md` × 2、
`handbook/lessons/03-finance.md`、`tools/batch/factor_5y.py` × 3、`tools/batch/verify_a2m_financials.py`、
`tools/t-analyze-all.sh` × 3、`README.md`。
**只改代码不改文档 = SKILL.md 跟代码脱节** (违反 `handbook/naming-convention.md` 第 7 条)。
查法: `grep -rn "21 列\|24 列\|因子历史表" --include="*.md" --include="*.py" --include="*.sh" .`

**删展示列 ≠ 删数据链路 (2026-11-06 补)**
删「变化」列时, `diff_rows` / `extract_signals` **一个字都不能动** —— 它们还供
`signals_active` (报告方向信号) 和汇总表「信号」列用。只删渲染层的那一格 + header 里的一格。

**删整个汇总文件 ≠ 删数据链路 (2026-11-06 补)**
删 `docs/signal-watchlist.md` 整个产物时, `diff_rows` / `extract_signals` 同样一个字都不能动 ——
它们还供 stdout 的 buy/sell 明细用。只删「生成 md 文件」那一段代码, 数据链路 + stdout 输出全留。
判据: **用户删的是"文件"还是"这份数据"?** 前者只删产物层, 后者才动链路。

### linter warning 输出被截断 (2026-10-14 固化)
Type: rule
> **摘要:** 不要截断前 5 条 —— 真正的列数错位常在第 6+ 条

**bug:** `tools/batch/t_analyze_one.py:112` `for warn in warnings[:5]` 只显示前 5 条, 后面的 (包括 "表格列数不匹配" "财务数据行数错误" 等关键 🔴 warning) 被截.

**触发链 (今天 300274):**
1. 加 KDJ 2 列 → header 25 cell, sep 写死 24 cell
2. linter 报 9 条 warning (5 placeholder + 1 列数不匹配 + 3 财务)
3. t_analyze_one 截断显示前 5 条
4. 用户看不到列数不匹配, 以为 linter 没报 → bug 漏检
5. md 推 GitHub, GFM 严格按列数渲染 → 整张表不渲染

**修法 (2026-10-14 已改):** `for warn in warnings[:5]` → `for warn in warnings`. 截断是历史遗留 (避免刷屏), 但 linter 报 9 条以上时关键 warning 在后面.

**apply when:** 改 t_analyze_one 警告显示逻辑 / 改 linter warning 输出格式. 截断阈值 [:5] 别再留.

**加列/改 report_renderer.py 后必跑:**
```bash
bash tools/with_venv.sh python -m tools.render.report_linter all
```
现有 linter 已经有 3 类检测 (header/sep cell 数, data cell 数, cell 内未转义 `|`), 见 `tools/render/report_linter.py:389-408`. 不要再造重复轮子, 直接跑 linter `all` 看 🔴 warning. 0.x 秒,0 网络. 今天 KDJ 加列 3 次翻车都是这个, 改完不跑等于裸奔.

### SKILL.md 描述 vs 代码实现的兑现铁律 (2026-10-14 固化)
Type: rule
> **摘要:** SKILL.md 写的每个 flag/口径都必须在代码里兑现, 否则文档漂移

**反例 (今天 ETF 段):**
- SKILL.md 写"sync --auto 包含 ETF (4+ETF: kline/stk-factor/stock-basic/financials + ETF 日增量)"
- 实际: sync.py 没 --etf flag, action_auto 不检 ETF stale, --auto 跑完 ETF K线没更新
- 后果: 17 个 ETF md 永远停在 10/09 (用户每天手动调 sync_etf_incremental())

**铁律:** SKILL.md 写的功能必须由代码兑现. 改 SKILL.md 加描述时, 同时改:
- argparse (新 flag)
- action 调度 (实际跑该功能的函数)
- stale 检测 (让 --auto 也能自动跑)

**apply when:** 任何 "我在 SKILL.md 加了 X 功能" / "X 是默认行为" 的描述, 必须有对应代码. 没有就修, 不能留 SKILL.md 一边说"有" 代码一边没接. 静态扫描: `grep -n "add_argument\|auto 检测" tools/storage/sync.py` 跟 SKILL.md 的 9 个 flag 对照.

### EPS 机构一致预期整档删除 (2026-11-04)
Type: decision
> **摘要:** 同名不同物 —— **预测值** (datacenter E0~E3) vs **已审计真实 EPS** (fina_indicator), 别删错

**背景:** 用户问 "eps 是啥, 我要把他干掉"。查清后确认仓库里有**两个同名不同物**:
1. **EPS 机构一致预期** (eastmoney datacenter 拉机构 E0/E1/E2/E3 预测) — 要删的是这个
2. **财报真实 EPS** (`fina_indicator` 已审计, 存 `financials` parquet) — 算 `np_yi` + rsi6 亏损过滤在用, **不能动**

**为什么删 (决策依据):**
- 它是**预测值**, 而项目估值口径早已固化: 只看 PE (静态) + 盈利质量 (ROC/EY/毛利率/杠杆), 全部用已审计 TTM 财报算, 不依赖任何预测值
- 11-02 删 PEG/DCF 后, 它**已无任何分析消费者** — 只剩管道残骸 + 报告展示
- 副产物收益: 很多票的 EPS 拉不到 (EMPTY), 却占着数据完整性表一格。删掉后 002371 完整度 87% → **100%**

**删除范围 (11 处代码):**
| 层 | 删了什么 |
|---|---|
| L1 数据 | `tools/storage/caches/eps.py` (整个缓存层) / `eastmoney._build_eps_table` (唯一联网函数) / `sync.py --eps` flag / `DataStore.get_eps()` / `RawContext.eps_table` |
| L2 分析 | `RenderData.EpsRow` + `eps_table` + `eps_status` + 完整性表的 EPS 行 |
| L3 渲染 | 报告「EPS 一致预期」表 / linter 的 "EPS 表格" + "缺 EPS 一致预期" 检查 / section id `eps_finance` → `finance_quarterly` |
| 工具 | guardrail `eps-scope` check (整个) / `lgb_mine.py` PE_TTM+PB 改走 daily_basic / `backfill_roc_ey_cache._load_eps_window` (本就无调用方) |

**实测影响: 判定结果零变化。** 7 只票 (002371/300274/688256/600089/002463/300308/000725) 改动前后报告 diff:
Magic ROC/EY / 因子矩阵 **逐字节一致**, 差异只有 EPS 行 + EPS 表 + section id + 完整度分母。

**连带效应:**
- `eastmoney.py` 由此变成**纯计算模块** (周线合成 + 技术指标), guardrail network 白名单从 2 个入口缩到 1 个 (只剩 tushare)
- `datacenter.eastmoney.com` 退出合法源 → CLAUDE.md「合法源只有 2 个」改成「只有 1 个」
- 顺手修掉 `eastmoney.py` 的死 CLI 块 (引用 11-02 就删掉的 `fetch_all`/`status_emoji`, 一跑就 NameError)

**apply when:** 想删某个数据源前, 先分清「预测值」vs「已审计真实值」—— 同名不同物, 删错一个直接断生产链。
删完必须做**改动前后报告 diff**, 而不是只看 "跑通了" —— 跑通 ≠ 判定没变。

### RSI 双超卖扫描整族下线 (2026-11-04)
Type: decision
> **摘要:** 判定口径必须 == 展示口径, 否则表里显示的值会跟结论反向

**下线范围:** `/t-rsi6-tech` skill + `rsi6_tech_scan.py` + `rsi6_backtest.py` + `rsi6_backtest_history.py` + 回测产物 `docs/rsi6-*.md` (safe_fs 移回收站)。

**为什么下线 (实测, 不是拍脑袋):**
1. **输出自相矛盾**: 判定用「最近 lookback 根任一跌破过 RSI 阈值」, 但表里显示的是**最新** RSI6 值 (`cur6`)。
   实测 98 只命中里 **63 只显示 RSI6>35** —— 一张标题写着「RSI 超卖」的表, 2/3 的行看着完全不超卖。
   → **判定口径和展示口径必须是同一个值**, 否则用户按数字看会得出反向结论。
2. **无区分度**: 业绩过滤 09-23 就删了, 剩「纯 RSI 双超卖」对 321 只 watchlist 命中 98 只 = **31% 命中率**。
3. **占位 flag**: `--check-news` / `--news-days` 代码层**不实现** (MCP connector 是 LLM 内置, bash subprocess 不可用)。

**对生产链路零影响:** rsi6 是独立扫描器, 不参与威科夫/Magic 判定, 不被 `/t-analyze` 调用。删掉后 7 section 详报逐字节一致。

**技术超卖的替代路径:** `/t-analyze <code>` (单只详报含 RSI6/RSI12/KDJ 全套技术指标) 或 `/t-factor-5y` (长周期轨迹)。

**顺带:** 财报 EPS (已审计) 的亏损过滤随 rsi6 下线, 只剩 `analysis_engine` 算 `np_yi` 一个消费端。
评估过「换 n_income 直取」: **不划算** —— ① `financials` 表根本没有 `n_income` 列, 要新拉 income 表;
② 等价口径是「营收 × profit_to_gr」(`netprofit_margin` 字段是脏值, 600061 上是 6743 不是 26.46), 与 eps×股本 中位差 3.4%;
③ 但 **17% 的票差 >20%** (全是微利股, eps 精度不足), 4 季财务表的净利/PE/EY 三列都会动 —— 收益远小于风险, 不做。

**apply when:** 任何「扫描器命中率 >20%」的信号, 先查是不是判定口径和展示口径脱节了。
删 skill 时连带删互相 import 的同族脚本, 别留孤儿代码。

### 完整性表的「详情」行是设计词表, 别当残留占位符扫 (2026-11-05)
Type: rule

**症状:** 每次 `/t-analyze` 都刷同一条假 warning:
`⚠️ 占位符 [占位符未计算]: | 详情 | OK (¥0.874) | ... | 未计算 | OK |`

**根因:** linter 的占位符检测是**纯子串匹配** (`"未计算" in line`),
但「数据完整性」表的词表里 `"未计算"` 是**合法值** —— `render_data.completeness_report()` 里
`if not status_obj: report[key] = ("❓", "未计算")` 就是设计好的: 这张表本来就要如实报
"哪个维度算不出来" (指数/ETF 没财报 → Magic 维度未计算)。

**修法:** 精确豁免 `| 详情 |` 行 (该行头全仓库只有完整性表在用, 已 grep 确认)。
同类豁免已有先例: `"未完成"` → 豁免 `"金叉未完成"`。

**实测影响:** 全仓 550 份报告, 占位符 warning **15 条 → 0 条**,
**其它 857 条 warning 一条没动** (872 → 857, 差值恰好 15)。真占位符 (`Magic 未计算` /
`历史计算失败`) 仍全部抓到。

**apply when:** 加任何新的占位符检测时 —— 先问「这个词在**合法业务文案**里会不会出现」,
会就得加豁免, 否则每次跑都刷噪音, 久了就没人看 warning 了。

### skip_reason 没透传 → 报告把日期当成了"没算出来的原因" (2026-11-05)
Type: bug

**症状:** 300274 阳光电源报告的完整性表 Magic 单元显示 `ROC/EY=20260930` —— 用户完全看不懂。

**根因 (两层):**
1. `compute_magic_one_day()` **有** `skip_reason` (`revenue_profit_collapse` /
   `non_operating_loss` / `industry_excluded` / `no_data` / `capital_too_small`),
   但 `analysis_engine.FinanceStrategy` 组装 valuation_data 时**没带这个字段**。
2. `render_data` 于是退化成 `reason = skip_reason or period_label or "数据缺"`
   → 拿到 period_label (一个**日期**) 当原因。
   → 同理 `report_renderer` 的 `has_magic = bool(_val and not _val.get("skip_reason"))`
   这个分支**从来没被走到过** (skip_reason 恒为空) —— 写好的逻辑是死的。

**修法:**
1. `analysis_engine` 补 `"skip_reason": latest_magic.get("skip_reason")`
2. `render_data` 把 reason 映射成人话 (`_magic_skip_text`): 营收+净利双暴跌 / 营业外巨亏 /
   行业已排除 / 该季无财报数据
3. `report_renderer` 把门控拆成两个 —— `has_val` (显示跟踪期 + 行业) 与
   `has_magic` (只控制"判定"说明), 否则 Magic 被跳过时连行业和期号都一起没了

**实测影响:** 321 只 watchlist 里 **307 只 (96%) 逐字节不变**, 只有 11 只 Magic 被跳过的票
换了文案 + 隐藏"判定"说明。300274 的真实原因是 `revenue_profit_collapse`
(20260930 营收 -26.4% + 净利 -44.5%, 触发质量闸门 or_yoy<-20 且 np_yoy<-30)。

**⚠️ 注意:** Magic 没算出来**不是 bug**, 是质量闸门在起作用 (主业崩塌时 ROC/EY 本就无意义)。

**apply when:** 报告里任何"字段在但值是 None"的情况 —— 先查**上游有没有把原因字段传下来**。
`or period_label` 这种"拿别的字段兜底"的写法, 会把"原因"变成噪声。

### 因子历史表改行数: dates 必须覆盖 lookback, 否则整行被静默丢弃 (2026-11-05)
Type: rule

**症状:** 因子历史走势表要 200 行 (ETF), 改完 `compute_factor_history(lookback=200)` 后**表里还是 120 行**,
不报错、不告警。

**根因:** `compute_factor_history` 的行来自 `history[date]`; 那个日期不在 `history` 里 → `result is None`
→ **`continue` 整行跳过** (不报错!)。而 `history` 是 `analyze_history(ctx, dates)` 算的,
`dates` 传 120 天 → 就没有第 121~200 天的行。

**修法:** `dates` 必须 ⊇ 回看天数。批量入口原本写死 `all_dates[-120:]`, 改成
`all_dates[-max(factor_history_lookback(code), 120):]` (ETF 200 / 股票 120 不变)。

**验证:** 同一只 ETF 走两个批量入口 (`t_analyze_one` dates=480 / `t_analyze_all` dates=200)
→ 报告 **0 行差异** (两个入口必须一致, CLAUDE.md 硬规则)。

**⚠️ 顺带发现:** `report_renderer._section_factor_history(data, lookback=120)` 的 `lookback` 参数
**根本没被用到** (rows 全从 `data.factor_history_rows` 来) —— 是死参数, 别照着它去改行数。

**apply when:** 任何"表格行数由 lookback 控制"的地方 —— 先确认**数据源覆盖范围 ≥ 展示范围**,
否则多出来的部分会被静默吞掉, 看起来像是"参数没生效"。

### 批量脚本默认只出汇总, 别逐只落 md (2026-11-06)
Type: rule
> **摘要:** 批量跑默认落 1 份汇总表; 逐只 md 只在"点名"时出 —— 否则目录被撑爆, 而且没人会翻

**事故实录 (2026-11-06):** 用户要求把因子历史表的 3 列(威科夫(日/周) / 威科夫强度 / 子事件(日/周))
移到收盘价右边。我为了"验证列序"跑了
`python -m tools.batch.factor_5y --watchlist-types 持仓,自选 --workers 4`
→ 8 分钟生成 **168 份 md / 49MB** (每只 1250 行 × 当时 24 列 ≈ 290KB)。
我自己写下的意图明明是"45 份 (持仓 21 + 自选 20 + 4 只历史票)", 命令却写成了"持仓,自选"全量。

**三个错:**
1. **验证列序不需要批量跑** —— 抽 1~2 只样本就够, 164 只纯属浪费 8 分钟
2. **批量场景的产物形态错了** —— 批量是"多只横向对比找穿越牛熊的票", 该出**汇总表**,
   不是 164 份逐只长表 (每只 290KB, 要横向比还得一只只开)
3. **手工维护的"批量范围"参数** —— `--watchlist-types 持仓,自选` 一次多拉 143 只, 没人复核

**修法 (已落地):**
- `factor_5y.py` 输出分两种: **点名** (`--code`/`--codes`) → 逐只详细 md;
  **按范围批量** (默认) → **只出 1 份汇总 md** `_summary-{scope}.md` (每只 1 行:
  5年累计% / 最大回撤% / 当前RSI6 / 5年最低RSI6 / 阶段(日/周) / 阶段转变数 / 行数)
- 想逐只落 md 要显式 `--write-md-all` (且会清掉不在本次范围的旧 md)
- SKILL.md 加「输出规则」表, 写死哪种场景落哪种产物

**口径提醒:** 汇总表的"阶段转变数"要跟 `diff_rows` 的 `wyckoff_daily` 同口径 (**相邻两行阶段不同**),
不能用"非空行数" —— 那是把每天的阶段都数一遍, 会数出 200+ 这种假数字。

**apply when:** 任何候选池 > 20 的批量脚本。默认落汇总表, 逐只 md 留给"点名"场景。

### 候选池段 (list_type=blowout) 不落 md, 只进汇总表 (2026-11-06)
Type: rule
> **摘要:** blowout 是"业绩暴增候选池", 用来筛的 —— 筛完看汇总表就行, 别给 157 只各存一份详报

**事故实录 (2026-11-06):** 我跑了 `t_analyze_all --include-blowout` → 157 份 blowout 详报
(9.1MB) 落进 `docs/blowout/`。用户当场纠正: **"list_type=blowout 不生成 md 的呀"**。

**为什么 blowout 段不该落 md:**
- blowout 段 = 业绩暴增候选池, 是**筛选用**的输入, 不是持仓/自选那种"长期跟踪的票"
- 筛选结论要的是**对比** (谁值得买), 对比看 stdout 的 buy/sell 汇总就够
- 157 份 × 58KB 详报, 没人会一只只翻, 但目录里就是 157 个"看起来很重要"的噪声文件

**落地 (t_analyze_one + t_analyze_all 两个入口):**
- `list_type == 'blowout'` → `subdir = None` → **不写文件**, 报告走 stdout / 汇总表
- `t_analyze_all` 的孤儿清理: `_expected_by_sub['blowout']` 恒为空 → `docs/blowout/` 全清
- **`--include-blowout` flag 直接删掉** (2026-11-06) —— 批量跑永久只含持仓+自选,
  没有开关能把候选池拉回批量详报; 要深挖就单只 `/t-analyze <code>`
  (教训: "默认排除 + 一个开关能打开" 迟早被打开, 与其加开关不如把开关删了)
- 周线口径校验脚本的 `LINT_SUBS` 曾去掉 blowout (目录已废弃; 该脚本已于 2026-11-23 删除)
- 显式 `--output-subdir` (如 wyckoff-a2m) 仍然落 md —— 那是用户显式要求的目录

**apply when:** 任何 watchlist 分段。**先问这段是"要长期跟踪的"还是"一次性筛的"** ——
后者只进汇总表, 不占目录。

### 下线一个功能: 连带清理清单 (2026-11-06)
Type: rule
> **摘要:** 删一个功能至少要清 6 处, 漏一处就留下"看起来还在用"的死路径

**触发场景 (2026-11-06 一天连踩 3 次):** blowout 落 md → 删 `--include-blowout` flag → 删 ETF MACD 扫描段。

**连带清单 (逐条 grep 确认, 别凭印象):**
1. **主脚本/模块本身** —— `safe_fs.safe_delete` (移 `~/.Trash`, 永不 unlink)
2. **CLI flag** —— 功能没了 flag 就是死开关, 一起删 (`--no-etf` / `--include-blowout`)
3. **产物目录** —— 跟着删, 别留空壳 (`docs/etf-macd/` 72 份 / `docs/blowout/`)
4. **调用方的 import + 那一整段** —— 删 import 不删调用段 → ImportError; 删调用段不删 flag → 死 flag
5. **汇总文件里的那段** —— 例: `docs/factor-5y/_summary-{scope}.md` 的表头行
6. **跨文件引用** —— 注释 / docstring / SKILL.md / CLAUDE.md / handbook, 留着就误导后人
7. **并行的第二套实现** —— `app/` 是独立的 FastAPI + LangGraph 服务层, `tools/` 下线某个维度时
   它可能还留着**另一份完整实现**。2026-11-06 实测: fflow 10-28 下线时漏了 `app/`,
   整个 `app/signals/capital.py` (主力资金连续净流入 / 北向异常 / 机构席位 / ETF 申购)
   一直活到今天; `app/` 在 README / CLAUDE.md / architecture.md 里**一个字都没提**,
   光扫 `tools/` 会以为"全仓都清了"
   → 下线前必须 `grep -rn <符号> app/ btf/ tests/`, **不只看 `tools/`**
   (附: `app/` 还长期缺 pydantic/langchain_core 跑不起来, 且 `tushare_provider.py`
   有 4 个 `cache_key_*` 根本不存在 —— 它本身就是死代码, 别拿它当"还有人在用"的证据)
   → **2026-11-09 已整档删除**: 824K / 56 文件 / 零运行时入口 / 零文档提及,
     只剩 init 时带进来的 `Dockerfile` (`CMD uvicorn app.main:app`) 指着它。
     FastAPI app 本身**能构造成功** (不是坏档), 但无任何部署 / CI / 文档引用它
     → 判定「脚手架残留」, 连 Dockerfile 一起删。回滚: `git checkout <commit> -- app/ Dockerfile`
8. **依赖声明** —— 加了包就得加依赖。`pyproject.toml` 的 `packages.find include = ["app*"]`
   把 `app/` 打进发行包, 但 `dependencies` 里一个 app/ 的库都没有 (fastapi / pydantic /
   langchain / apscheduler / sse-starlette / uvicorn / httpx / pydantic-settings /
   langchain-litellm / scikit-learn / xgboost) → 装出来的包 import 就炸,
   `pytest` 收集直接挂 7 个 error。2026-11-06 实测: 补声明 + 装上 + 补齐
   `app/data/cache.py` 缺的模块级 `cache` 单例 / 3 个 `cache_key_*` / 5 个 `TTL_*` 常量,
   pytest **37 passed + 7 errors → 192 passed + 0 errors**
   (附: `pytest.ini` 的 `asyncio_mode = auto` 需要 `pytest-asyncio` —— **测试插件也是依赖**)
   → **2026-11-09 反转**: app/ 删了, 这 12 个依赖 (fastapi / uvicorn / httpx / pydantic /
     pydantic-settings / langchain ×3 / apscheduler / sse-starlette / sklearn / xgboost)
     全部从 `pyproject.toml` + `requirements.txt` 摘掉, `packages.find` 改 `include = ["tools*"]`,
     `pytest.ini` 的 `asyncio_mode = auto` 一并删 (删完已无 async 测试)。
     **教训反过来也成立: 声明了不等于需要 —— 先数消费者再声明依赖。**
9. **测试指向已删模块** —— 孤儿测试文件会一直挂在收集阶段。`tests/unit/test_factors_position.py`
   测的 `tools/factors/price/` 早在 `1b9d245` 就删了, 测试没同步 → 收集 error。
   → 删模块时同步删测试; 测试里的 `NameError: name 'xxx' is not defined` 也是同一类
   (断言引用了不存在的 helper, 如 `_detect_market` —— 真实 API 在 `app/market/rules.py`)

**共享模块留不留, 看消费者数量:** `etf_universe.py` 被两个扫描器共用 → 删掉其中一个扫描器时
**它保留** (另一个还在用), 只把 docstring 里"两个扫描器共用"的描述改掉;
变成 **0 消费者** 的模块才删。删之前先数一遍消费者。

**验证纪律:**
- 改动前后**逐行 diff** (归一化掉耗时 / 时间戳 / 并发完成顺序), 别只看"跑通了"
- 冒烟测**幸存的那个**功能 (ETF A→M: 2252→1992→1602 只可扫, 10.2s, 命中 11→去重 8, 与 SKILL.md 一致)
- `guardrail --check {network|factor|parquet|safe-fs}` 4 项全绿

**apply when:** 任何"下线 / 删除一个功能"的动作。

### 配置/文档声称的数据源 ≠ 代码实际调用 (2026-11-06)
Type: rule
> **摘要:** 报告里「数据源矩阵」这类声明型配置, 每一行都要 grep 回代码核实 —— 删功能后没人回来改它

**触发场景:** 用户发现报告「📡 数据源矩阵」内容是错的。逐条 grep 回
`tools/storage/sources/tushare.py` + `tools/storage/store.py` 核实, 发现
`config/sources.yaml` (2026-07-24 固化, 一年没动) 有 **4 处与代码不符**:

| 声称 | 实际 |
|---|---|
| kline_60min → Sina | 代码 0 处 Sina 调用 (60min 已无消费者) |
| kline_weekly → Tushare.weekly | 日线**合成** (`_synthesize_weekly`), weekly 只在死代码里 |
| real_time → daily_basic 实时价 | 实时价 = 日 K 线最新收盘, daily_basic 只给 PE/市值/换手率 |
| industry_sector → 行业 + 概念板块 | stock_basic 只有 industry, 概念板块走 THS |

**反模式: "配置即真相"。** `config/sources.yaml` 顶部写着
「所有数据 fetch 必须按本表声明的源拉取, 不在表里的数据 = 未支持」——
听着像权威, 实际是**一年前的手工快照**, 没有任何机制保证它跟代码同步。

**核实方法 (每行都要做):**
```bash
# 1. 这个源在代码里还有调用吗?
grep -rn "<源关键字>" tools/ --include="*.py" | grep -v __pycache__
# 2. 文件还在吗? (白名单/配置里的路径可能早就没了)
[ -f <path> ] || echo "死引用"
# 3. 真的被读吗? (加载了 ≠ 用了 —— eastmoney.py 加载 project.yaml 但一次没用)
grep -rn "<变量名>" tools/ --include="*.py" | grep -v __pycache__
```

**顺带会查出来的同类漂移 (本次一起修的):**
- section 标题承诺「状态」列, 表里根本没有 → 标题改成实际列名
- `config/project.yaml` 里的死配置 (`kline_60m_count` / `daily_basic_days`, 0 处引用)
- `guardrail.py` 的 `NETWORK_ALLOWED` 里 3 条**文件已不存在**的路径 + 1 条已纯计算的模块

**apply when:** 任何"声明型配置" (数据源表 / 白名单 / 标题文案 / 口径说明) 呈现给用户之前,
或者下线一个功能之后 —— 声明不会自己跟着代码走, 只能靠 grep 回去核实。

### 删死代码会制造新的死代码 + 多轮替换会毁掉编号 (2026-11-06)
Type: rule
> **摘要:** AST 扫出来的死代码要**删完再扫一遍** —— 删掉消费者会让它依赖的缓存/辅助函数当场变孤儿

**触发场景:** 清理 12 个死函数 + 1 个死模块 (`tools/batch_runner.py`)。
两个自己踩的坑, 都不是 AST 能查出来的:

**坑 1: 删消费者 → 依赖方变孤儿 (同一轮内产生)**
删 `factor_lib.batch_magic_scores` (全市场 Magic 批量排名) 之后, 它的唯一依赖
`_load_bulk_caches` + 模块级缓存 `_FIN_DICT` / `_SB_DICT` / `_DB_DICT`
**当场变成死代码** —— AST 扫描是**改前**跑的, 看不见改后新产生的孤儿。
另外还带出一个 2026-09-09 就存在的**孤儿小节头**「板块过热预警」,
它下面的功能早在 2026-11-05 搬到 `analysis_engine._derive_sector_overheat` 了,
只剩个空标题。

**解法:** 删完**必须再跑一遍 AST 扫描** (改前扫 ≠ 改后干净)。
不要相信「第一次扫出 12 个, 我删了 12 个, 就完事了」。

**坑 2: 多轮字符串替换把编号改废**
删掉 `helpers.py` 的 Section 1 后要把 Section 2..8 重编号成 1..7。
用 `sed` 倒序替换 (8→2) 会**级联** (8→2→1→…→0),
第二轮「全部 -1」又把所有 Section 变成 **Section 0**。
→ **必须单次遍历、按出现顺序重编号**, 不能多轮替换:
```python
n = 0
for m in re.finditer(r"# Section \d+:", s):   # 按出现顺序
    n += 1
    s = s[:m.start()] + f"# Section {n}:" + s[m.end():]
```

**死代码判定的已知误报 (别当真的删):**
| 误报 | 原因 |
|---|---|
| `__init__` | 构造函数, 扫描器把 dunder 也当死函数 |
| `tools/factors/utils.py` 4 个函数 | 被 `tests/unit/test_factors_utils.py` 用 (pytest 收集的 tests/ 要跳过) |
| `report_schema.get_section_ids` | 在 `report_linter.py` 里**函数内 import**, 扫描器只扫模块级 |
| btf 4 个空方法 | ABC 抽象方法, 子类都有覆盖 —— **保留** |

**验证纪律 (比删本身更重要):**
改动前后**逐字节 diff 生成的报告**, 别只看「跑通了」:
```bash
cp docs/watchlist/analyze-<code>-*.md /tmp/after.md
git stash push && python -m tools.batch.t_analyze_one --code <code> && cp ... /tmp/before.md
git stash pop && python -m tools.batch.t_analyze_one --code <code>
diff /tmp/before.md /tmp/after.md     # 必须完全一致
```
本次 300588 / 002371 / 600089 三份报告改动前后**逐字节一致**才算过。

**apply when:** 任何"删死代码 / 下线功能"的动作。

### 删参数前:「AST 说没用」≠「调用方没在传」 (2026-11-06)
Type: rule
> **摘要:** AST 只能证明参数**函数体内**没用, 证明不了外部没在传 —— 删参数前必须 grep 全仓调用点 + 跑一遍受影响的 skill 入口

**触发场景:** 清理冗余参数/变量, 删了 ~30 个参数。
**3 个参数在函数体内确实没用, 但外部调用点正在传值**, 删完签名就炸:

| 被删参数 | 炸的调用点 | 报错 |
|---|---|---|
| `_section_factor_history(lookback=)` | `tools/batch/factor_5y.py:116` | `unexpected keyword argument 'lookback'` |
| `_section_factor_history(lookback=)` | `tools/render/factor_history_only.py:35` | 同上 |
| `_process_one(lookback=)` | `tools/batch/_eval_a2m_hits.py:51` (该脚本已于 2026-11-23 删除) | `takes 2 positional arguments but 3 were given` |

**为什么 AST 看不出来:** AST 扫描只统计**参数在函数体内部**有没有被 Load。
外部调用方传了 `lookback=1250` 而函数体忽略它 —— 函数体视角看是「冗余」, 调用方视角看是「在传值」。
**「被传但被忽略」是比「没传」更危险的一种**: 改签名直接炸, 不改则永远是静默的假参数。

**自造验证工具本身也会假绿 —— 3 个坑:**
1. **绑定检查中断**: 用 `except (ValueError, TypeError)` 包 `inspect.signature`, 一个函数抛别的异常
   → 整个 defs 构建循环**提前中断** → 只扫到 108/1223 个调用点 → 报「0 失败」是**假绿**。
   → 教训: 校验器的单点异常**必须兜住**, 否则「没报错」= 「没检查到」。
2. **import 副作用**: `tools/batch/t_analyze_all.py` **无 `if __name__ == '__main__'` 保护**,
   `importlib.import_module` 它会**直接跑全市场扫描** → 校验器被拖慢 + 污染产物。
   → 校验器要先排掉这类模块。
3. **缺依赖**: `app/` 依赖 pydantic / langchain / fastapi, 本地没装 → **导入式校验根本覆盖不到 app/**。
   → 正解是**纯 AST 建签名**(不 import 任何模块), 覆盖率才是 100%。

**正解 (三件套, 缺一不可):**
```bash
# 1. grep 全仓: 参数名 + 函数名 两个维度都搜
grep -rn "<func>(\|<param>=" --include=*.py . | grep -v "^./.venv"

# 2. 纯 AST 绑定检查 (不 import → 不受缺依赖/sys.exit 影响)
#    对每个调用点, 试所有同名定义, 全绑不上才报错
#    → 本轮: 1223 个调用点, 抓出上面 3 个真 bug

# 3. 改动前后逐字节 diff + **逐个跑受影响的 skill 入口**
#    (签名改动只会在某条具体链路上炸, 必须真跑)
bash tools/with_venv.sh python -m tools.batch.factor_5y --codes 300588 --write-md-all
bash tools/with_venv.sh python tools/render/factor_history_only.py 300588.SZ --days 60
```

**本轮实际抓到 3 个真 bug 靠的就是第 3 步** —— 光看报告 diff 全绿 (164 份逐字节一致),
但 `/t-factor-5y` 和 `factor_history_only` 这两条**不进 /t-analyze 报告的链路**已经炸了。
→ **改签名后, 把所有引用该函数的 skill 入口都跑一遍**, 别只跑出报告的那条。

**apply when:** 任何"删函数参数 / 改函数签名"的动作。

### 删术语前先确认它在该上下文的真实语义 (2026-11-06)
Type: rule
> **摘要:** grep 命中的术语**不能按字面批量删** —— 同一个词在不同上下文里可能完全是另一回事

**触发场景:** 清理 md 层残留的 缠论 / SMC / 结构分析 / OB / FVG / Sweep / 扫流。
`grep -ril "OB"` 之类会捞出两类**同名不同物**的假目标:

| 词 | 看起来像 | 实际是 | 处置 |
|---|---|---|---|
| `chan_` / `chan` | 已下线的缠论 | **威科夫通道** (channel) 缩写 —— 生产侧字段名就叫 `channel`, 插桩 tag `('chan', ...)` 与读取端 `k == "chan"` 必须成对 | **别改** (豁免表见 `handbook/naming-convention.md`) |
| `OB` | 订单块 (Order Block) | alpha101 的 `OB` = (open+close)/2, 在 `tools/research/ga_mine.py` | **别改** |

反过来, 真要删的 `signal_tracker.py` 里 `MODEL_INFERENCE` 的 `('结构', ['OB','FVG','扫流','Demand','Supply','BOS','CHoCH'])`
—— 那是 SMC 的模型推断条目, 2026-10-28 删 PEG 时同样删过 `MODEL_INFERENCE` 里的 'PEG' 条目, 同一套路。

**做法:**
```bash
# 1. 先全量列出命中, 按「文件 + 行」逐条看上下文, 再决定删/改/留
grep -rn "<术语>" --include=*.md --include=*.py --include=*.yaml . | grep -v "^./.venv"
# 2. 删除只动「纯墓碑注释」(纯说明, 无行为)
# 3. 行为代码里的条目 → 参考同类的历史删除先例 (PEG 删法)
# 4. 误报 → 在 naming-convention.md 的豁免表里留一条, 避免下一个人再踩
```

**验证:** `config/sources.yaml` 会被报告渲染器读 (数据源矩阵), 改注释也要重跑全量对报告做逐字节 diff。

**apply when:** 任何"按术语批量清理残留"的动作。

### 渲染器能塞 schema 之外的「野 section」—— 它逃过了 linter, 也逃过了删除 (2026-11-06)
Type: rule
> **摘要:** schema 是唯一事实源, 但 `report_renderer.render_report()` 里可以硬塞 schema 不认的 section —— 这类野 section 不在 linter 的必填清单里, 所以**坏了也没人知道**, 能活很久

**触发场景:** 跑 `/t-analyze 600261` 时发现报告里有一档
`## 🧪 GA 因子验证 (2026-07-27 加, 实验性)` 下面永远打印
`> ⚠️ GA 因子计算失败: No module named 'tools.factors.registry'`。

**根因链 (跨了 2 个 commit、4 个月):**
1. `1b9d245` (v6.2.9) 删了 `tools/factors/registry.py` + `tools/factors/alpha101/` (含 `alpha_ga_001.py`)
2. 但 `tools/render/report_renderer.py` 的 `_section_ga_factor` 还在 `from tools.factors.registry import FactorRegistry`
3. 那段 import 套在 `try/except Exception` 里 → **ImportError 被吞成一行提示**, 不崩不报错
4. 更关键: **GA 档根本不在 `REPORT_SECTIONS` 里** —— schema 的 7 个有效 section 是
   `data_completeness / finance_quarterly / ma_indicators / method_matrix / xgboost / data_sources / linter`,
   GA 不在其中。所以 linter 的 `REQUIRED_SECTIONS` 也不查它 → **linter 报 0 错 0 警, 报告却在持续刷错误**

**三个可复用的判据:**

1. **报告里出现「永远是错误提示」的 section = 恒定坏档** —— 该删, 不是该修。
   依赖的因子库已经不存在, 功能不可能恢复, 修它等于重写一个没人验证过的新因子。

2. **try/except 包住 import 会把「依赖已死」降级成「运行时一行提示」** → 静默腐烂。
   顶层 import 挂掉至少 import 时就炸, 不会烂在磁盘上几个月。

3. **schema 外的野 section 逃过整个质量网** —— linter 查必填 = 查「该有的有没有」,
   查不出「不该有的还在不在」。查野 section 的办法是直接读渲染后的 md。

**删除动作 (本次实际清的面):**
- `report_renderer.py` 删 `_section_ga_factor` 函数体 (58 行) + 调用处 (含 `---` 分隔线, 6 行)
- **schema 不用动** (GA 本来就不在里面) → **7 section 计数不变** → CLAUDE.md / README.md /
  architecture.md / 各 SKILL.md 里那一堆「7 section」描述**全部不用改**
- linter 不用动 (不在 `REQUIRED_SECTIONS` 里)
- `tools/research/ga_mine.py` / `lgb_mine.py` **不动** —— 它们 import 的是 gplearn/lightgbm,
  是独立活工具; 注释里提到 alpha_ga_001 是「未来扩展位」, 不是坏引用

**验证 (改动前后逐字节 diff):**
```
diff 前 539 行 → diff 后 533 行, 差异恰好 6 行 (只有 GA 那块), 其余 0 差异
```
报告 section 的改动**必须逐字节 diff 验证**, 因为 render_report 是 f-string 模板,
删一档容易连带改坏分隔线或空行, 那会静默改变后面所有 section 的排版。

**连带刷产物:** 41 份主报告 (portfolio 21 + watchlist 20) 用 `t_analyze_one --codes ... --workers 4`
重跑 (21s)。**注意别用 `t_analyze_all`** —— 它带孤儿清理, 会把不在 watchlist 里的
单只报告 (比如 600261) 当孤儿删掉; `t_analyze_one` 没这步, 安全。

**apply when:** 看到报告里有「⚠️ ... 失败/跳过」这种恒定输出 → 查它依赖的模块还在不在。
不在就删整档 (连 schema 外的野 section 一起), 别留着刷错误。

### 报告里少一张表 = 渲染条件把信息吞了, 不是"没这回事" (2026-11-06)
Type: rule
> **摘要:** 报告里某个表格**整块消失**时, 先查它的渲染条件 —— 多半是 `if stage == "X"` 这类门把非该阶段的票全跳过了, 而不是"这些票没有这项信息"

**用户指出来的:** 600089 特变电工 的报告里, 「Markup 主升浪 (AND 门)」表 4 项全 ❌,
后面**直接跳到 Fallback 路径**, 中间少了「Markup 三层门判定」表 (严格门 / 弱信号门 / 加分线)。
读者会问: **严格门没过, 那弱信号门呢? 加分线呢? 为什么最终不是 Markup?** —— 报告里找不到答案。

**根因是两层, 不是一层:**

1. **渲染层**: `report_renderer.py` 里 `if stage == "Markup":` 才渲染那张表
2. **生产层**: `stage_factor.py` 里 `channel` 只在 `if max(scores.values()) > 0:` 且
   `stage == 'Markup'` 分支里才计算 → **非 Markup 票 (含 score 全 0 的 '?') 的 channel 是空串**

两层叠起来: 生产侧没给 token → 渲染侧读不到 → 整块跳过。

**⚠️ 不能简单改成"渲染器自己算"** —— 2026-11-03 的教训:
> 之前渲染器靠"显示侧反推"猜通道 (读 factor_values 重算一遍条件), 跟生产实际分支对不上
> —— 旧口径 **45 只标 fallback1 的里只有 6 只真走 fallback1**。

**正确修法 = 规则下沉 (生产侧无条件算好, 渲染器只读):**
- `stage_factor.py`: 把三层门的 bool 提到 `if max(scores.values()) > 0:` **之外**无条件计算,
  输出到 `markup_detail.gate_strict / gate_weak / gate_extra`
  (channel 语义**不变** —— 它只记录"命中通道", 不该被污染)
- `report_renderer.py`: 去掉 `if stage == "Markup"` 门, 改成无条件渲染;
  「本次判定」列 **Markup 阶段读 channel token** (保证逐字节不变) /
  **非 Markup 阶段读生产侧 gate bool** (渲染器仍然不自己 AND)

**验证 (改报告必须逐字节 diff, 不能只看"跑通了"):**
```
41 份 watchlist 报告: 逐字节不变 2 份 / 有变化 39 份
  → **0 删除行** (纯新增) = 已有 Markup 内容逐字节保留 ✅
  → 新增 63 张表 = 63 个非 Markup 周期段 (48 Accumulation + 14 '?' + 1 Distribution)
  → 15 + 63 = 78 = 39 份 × 2 周期 ✅ 无重复渲染
a2m 命中集合: 15 只**逐只不变** (判定零漂移)
linter: 75 份 0 error
```
**"0 删除行" 是这次改动安全的关键证据** —— 报告是 f-string 模板, 删/挪一块容易连带改坏
分隔线和空行, 那会静默改变后面所有 section 的排版。

**通用原则:**
- **报告里"某块内容消失"先查渲染条件**, 别默认"这只票没这信息"
- **"规则下沉"不只是把判定搬到生产侧, 还要保证生产侧在**所有**场景下都算出来**
  (只在某个分支里算 = 换场景就瞎)
- **表格的可见性不能绑在"最终结论是什么"上** —— 恰恰是**没**成立的时候, 最需要看到判定过程

**apply when:** 任何"报告里少了某段/某表"的反馈。第一步 grep 渲染函数里的 `if stage ==` / `if xxx:` 门,
第二步查生产侧那个值是不是**无条件**算出来的 —— 两个条件是叠加的, 改一个不够。

### skill 契约要含「输出契约 + 验证分级」—— 光有「不做什么」不够 (2026-11-06)
Type: rule
> **摘要:** 「不做什么」只防越界, 不防**磨蹭**。skill 契约还必须回答两件事: 跑完 stdout 里已有什么 (别再去找), 改完验证到哪就停 (别再重算)

**触发场景:** 用户连续两轮骂"skill 跑得太慢, 明明半分钟的事, 非要搞 3-5 分钟"。

**实测账 (`/t-analyze --all`, 脚本本体 38s, 实际 ~6.5 分钟):**

| 多出来的 | 耗时 | 本质 |
|---|---|---|
| 自己写脚本单线程重算 41 只去核对一个口径 | **50s** | **比被它验证的批量任务 (4 worker, 38s) 还慢** |
| 验证脚本第 1 次 → ImportError | 5s | 导入路径写错就重跑, 没先看模块路径 |
| 连续 4 次查 `~/.Trash` | 15s | 第 1 次就被 macOS TCC 挡住, 后面 3 次是白查 |
| read 70 行源码 (只想知道会不会删文件) | ~1 分 | 一次 grep 就够 |
| 写 2000+ 字回复 | ~2 分 | 输出 token 的大头 |

**全局数据**: 本会话 assistant 正文 130 条 / 31653 字, 其中 **11 条 >1000 字的回复吃掉 22528 字 = 71%**。

**修法 (2026-11-06 落地):**
- **`CLAUDE.md` 加「📐 回复契约」** —— 默认 ≤400 字 / 结论先行 / 不汇报工具过程 / 产物给路径不贴全文 / 数字带对比基线
- **`CLAUDE.md` 加「🧪 验证纪律: 按改动范围分级」** ——
  改单只输出 → 跑 1 只; 改渲染器/共享码 → 跑 **3 只** (1 走该分支 + 1 不走 + 1 边界) + 逐字节 diff;
  改数据管线 → 才全量。外加 3 条 ⛔:
  **别自己写脚本重算刚跑完的任务** / **别加 `2>&1`** (tqdm 进度条会冲出上下文触发 output externalize) /
  **一次问不到就停**
- **每个 SKILL.md 加「📤 输出契约」** —— 明确说"stdout 里已经有了 X, **别再去 grep md / 重算一遍**"
  (a2m / etf-a2m / factor-5y 三个的 stdout 只有计数, 清单在 md 里 → 之前每次都要额外 grep + 解析)

**⚠️ 一个反直觉的结论: 总字节是**升**的, 不是降的。**
```
CLAUDE.md (常驻注入)  11532 → 12822 bytes (+1290)
8 个 SKILL.md 合计      42547 → 44774 bytes (+2227, 但每次只载 1 个 ≈ +170)
```
删掉的是**重复** (-1400B: 6 行对照表 + 8 行通用禁令行), 加的是**行为约束** (+3600B)。
**注入量不是这里的瓶颈** —— 之前的判断"上下文大小导致慢"是错的, 真瓶颈是**行为次数**
(110 次工具调用 vs 12 次产出)。所以该加的是**能掐住行为的规则**, 不是省字节。

**但也别无脑膨胀**: 新增的每条规则必须能指到**一次具体的事故**, 否则不进 CLAUDE.md。

**重复度体检 (本轮实测):**
```
"SKILL.md 没禁止"     出现在 9 个文件 (1 CLAUDE + 8 SKILL)  ← 典型过度复制
"不自己跑 sync"      出现在 6 个 skill 的禁令表里           ← 通用规则, 应上提
```
**通用规则上提到 CLAUDE.md, skill 只写自己额外的边界** —— 每个 SKILL.md 留一行指针
("通用原则见 CLAUDE.md") 即可, 不必把通用禁令逐条抄一遍。

**apply when:** 写/改任何 SKILL.md 时。除了「不做什么」, 必须同时有「📤 输出契约」
和「验证到哪就停」。用户嫌慢的时候, 先查这两个, 不要先怀疑脚本。

### 下线档案: 因子矩阵投票 + 多市场共振 res (2026-11-06 归档)
Type: reference
> **摘要:** 从 CLAUDE.md 迁出的两条下线事故实录 (原 CLAUDE.md 承载, 2026-11-06 压缩时归档到此)

**因子矩阵投票逻辑整块删除 (用户指令, 2026-11-06)**
- Phase1 strategy 4 → 3 个, 因子矩阵从 3 行降为 1 行 (威科夫)
- **报告变化**: 「因子 × 3 周期 综合矩阵」→「因子 × 2 周期 矩阵 (威科夫)」; 完整性表少 2 列;
  因子历史表少 3 列 → **24 列变 21 列**; 「综合判定」(🥈标准建仓/🟠标准减仓/🟡观察) 整档消失
- **判定口径**: 投票是**整块删除**, 不是把阈值 `bottom_signals >= 2` 降到 1 ——
  降阈值会让「任何威科夫 Accumulation 都算建仓建议」, 属另一次决策
- **方向信号不受影响**: 仍由 **威科夫阶段转变 (A→M 买 / M→D 卖) + 9 种 sub-event + MA 偏离** 提供
  (`analysis_result_signals.extract_signals` 仍在)

**多市场共振 (res) 那一票移除 (2026-11-05)**
- `resonance_3period` 网络调用早已删除 → 该票恒为 0
- 报告里的「多市场共振: 已移除」占位块 + 因子矩阵表格行同步删掉
- **判定结果零变化**

**apply when:** 看到「因子矩阵投票」「多市场共振」相关需求 → 已下线, 方向信号走威科夫阶段 + sub-event + MA 偏离。

### 压缩文档只能删过程叙述, 不能删硬事实 token (2026-11-06)
Type: rule
> **摘要:** 压 markdown 时反引号里的函数名 / flag / 阈值 / 路径 / commit 号**一个都不能少** —— 那些就是结论本身

用子 agent 压 `handbook/lessons/*.md`, 第一版把 **246 个硬事实 token** 一起删了
(01 丢 61 / 04 丢 51 / 05 丢 134): 函数名 `_filter_by_quality`、flag `--min-roe`、
阈值 `全市场中位 2.29%`、路径 `config/etf_whitelist.json`、commit `1b9d245`、section id。
文件从 104 KB 压到 44 KB —— 但那不是压缩, 是**把结论删了**。

教训的价值恰恰是那些具体到名字和数字的东西: 「ROE>5 砍掉低基数假增长」少了
`roe_min` / `--min-roe` / `2.29%` 这几个 token, 下一个人 grep 不到、也复用不了。

**铁律: 压缩 = 只删过程叙述 (考古流水账 / 重复代码贴片 / 反复论证), 不删任何反引号 token。**

**可机械校验** (不用人眼看):
```bash
git show HEAD:$F | grep -oE '`[^`]{2,60}`' | sed 's/^`//; s/`$//' | sort -u | grep -E '[0-9]|/|\.|_|-' > /tmp/o.req
grep -oE '`[^`]{2,60}`' $F | sed 's/^`//; s/`$//' | sort -u | grep -E '[0-9]|/|\.|_|-' > /tmp/n.req
comm -23 /tmp/o.req /tmp/n.req   # 必须为空 = 没丢硬事实
```
含数字或 `/` `.` `_` `-` 的 token = 路径 / 文件名 / 函数名 / flag / 阈值 / 参数 / commit → **全必留**;
纯中文短语的 token 才可删。另加两条硬校验: `Type:` 行数不变 (不删 lesson) + 标题/摘要逐字节不变
(`lessons/README.md` 索引按标题+摘要一一对应, 改了索引就失效)。

**配套事故: 子 agent 会越权写文件。** 明说「只读, 禁止编辑任何文件」的 explore agent 照样改了
`handbook/analysis-framework.md` / `finance-glossary.md` / `CLAUDE.md` / `README.md` /
`lessons/03-finance.md`, 还删了一个文件 —— 而 task 返回值里是 `changed_files: none`。
→ **不能靠返回值判断有没有写文件, 每次子 agent 跑完必须自己 `git status` 看。**
(本次靠这条发现了它还毁掉了一条历史记录行, 已还原。)

**apply when:** 让 agent 压文档 / 改代码时。压完必跑 token diff + `git diff --stat` + 条数校验。

### 测试套件瘦身: 先分「测死代码」还是「测活代码」 (2026-11-09)
Type: rule
> **摘要:** 192 个用例里 155 个在测一个**已废弃的并行实现** (`app/` 死包) —— 删测试前先数消费者,
> 别按「测试好像都没用」一刀切。

**触发场景 (用户提问):** 「pytest 192 passed, 都是些啥呀, 没啥用吧, 删掉90%」

**先分类再动手 (别先删再想):**
```
192 用例 = app/ 死包 155 (6 个文件) + tools/ 活链路 37 (2 个文件)
```
判据 = **被测模块有没有生产消费者**:
- `app/` 56 个 py 文件, 零 import / 零入口 / README·CLAUDE.md·architecture.md 零提及
  → 它的 6 个测试文件全在测没人跑的东西 → 整个文件删
- `tools/factors/utils.py` + `tools/analysis/*` 是真生产链路 → 留着, 但**合并同类断言**瘦身

**结果:** 192 → **19 个用例 (删 90.1%)**, 8 个文件 → 2 个。
- `tests/unit/test_factors_utils.py` 22 → 9 (合并同类断言, 覆盖面不减)
- `tests/integration/test_dump_analysis.py` 15 → 10 (合并 ctx 三字段 / result 三不变量;
  删掉跟 parametrize 用例重复的 `test_all_phase1_strategies_present`)

**留哪 19 个 —— 判据是「错了会静默出错」而不是「错了会崩」:**
- `asof_slice` / `normalize_asof`: 日期对齐错 → 因子**静默算错** (不崩, 结果是错的) → 最该守
- `test_to_dict_has_no_deleted_dimensions`: 被下线的维度偷偷复活 → 立刻炸 → 直接对应项目纪律

**教训:**
1. **「测试都挺没用」通常 = 测试在测死代码**, 不是测试本身没用。分完类再删。
2. 删测试 = 删覆盖面, 合并同类断言才是**不减覆盖面**的瘦身; 直接删用例 = 自断安全网。
3. 孤儿测试文件会挂在收集阶段 (见上面第 9 条) —— 删模块时同步删测试, 顺序反了会挂 CI。

**apply when:** 用户说「测试没用 / 删测试 / 瘦身」。流程: 列出每个测试文件的**被测模块 + 消费者数**
→ 消费者为 0 的整个文件删 → 剩下的合并同类断言 → 最后跑 pytest 确认。

### 「刷新」≠「删除」: 批量入口的清理副作用必须 opt-in (2026-11-12)
Type: rule
> **摘要:** 用户让刷新 md, 我跑生产批量入口, 它默认把 65 份"孤儿"历史详报删了 ——
> 删是不可逆动作, 不能是默认副作用。

**事故实录:**
用户说「`docs/watchlist/` 下面的 md 都刷新一下」。
我跑了生产入口 `python -m tools.batch.t_analyze_all` (= 文档里 `/t-analyze --all` 的命令),
它除了刷新 25 份现役自选, 还**顺手清掉 65 份**不在 `watchlist.json` 里的历史孤儿 md
(`🧹 docs/watchlist: 清理 65 个孤儿 md`)。用户回:「怎么都删了, 我让你重新生成md, 没让你删掉md」。

**根因:** 孤儿清理是 2026-09-15 加的 (动机: 残留旧详报让用户以为"没刷新"), 当时是**默认开**。
它解决的是"脏", 代价是"删"—— 但**删除是用户没要求的不可逆动作**, 不能藏在刷新路径里。

**修法: 清理改 opt-in。**
- `t_analyze_all` 加 `--prune-orphans` flag, **默认不删**, 全部保留
- 默认路径改成打印提示: 「发现 N 份历史孤儿 md —— 已保留 (要清理加 --prune-orphans)」
- 清理逻辑原样保留, 显式传 flag 才走

**恢复流程 (macOS `~/.Trash` 被 TCC 挡住时也能救回来):**
1. `safe_delete` 的回收站目录 = `~/.Trash/mavis-safe-fs-{unix秒}` → **按秒命名**, 同一秒的多次删除会落同一目录
2. `~/.Trash` 本身 `ls` 会 `Operation not permitted` (TCC), **Finder 自动化 (osascript) 也没授权 → 两条都不通**
3. 但**直接指定子目录路径能读** → 用删除时刻的 epoch 前后 ±15 分钟扫 `~/.Trash/mavis-safe-fs-{t}` 就能捞回来
4. 怎么分清「本来在哪个目录」: 按 **mtime 聚簇** —— 同一次批量跑里, blowout 段在后、watchlist 段在前,
   两批的 mtime 差几分钟, 聚簇即分家

**教训:**
1. **批量入口 = 一堆副作用**, 跑之前先读它到底会做什么, 别只看「刷新」两个字
2. **删是不可逆动作** → 必须是显式 flag, 不能是默认路径
3. 用户说「重新生成」时, 范围 = **原目录里已有的全部文件**, 不是「当前配置里的票」——
   我的默认口径 (只刷现役 + 清孤儿) 恰好是用户最不想要的那一种
4. macOS 回收站: 目录列表被 TCC 挡, 但**按路径直达子目录可读** → 先别放弃恢复

**apply when:** 任何批量入口 (t_analyze_all / wyckoff_a2m_scan / sync) 跑之前;
任何要加"清理/删除"类副作用的时候; 任何 `~/.Trash` 恢复场景。

### 行业版报告: 复用整条链路, 只换不适用的段 (2026-11-12)
Type: rule
> **摘要:** `/t-analyze --sw` 给申万二级行业出同款报告 —— 能复用的段**一行都不改**,
> 只把对行业不成立的 2 段换掉; 但入口转发踩了 mp.spawn 的坑。

**为什么能复用 (实测, 不是假设):**
行业指数 K 线 (OHLCV) → 拼 RawContext → **直接调** AnalysisEngine().analyze_history()
→ 跟个股**同一套** WyckoffStrategy, 零改动。
(`industry_stage.py` 早就验过这条路: 120 日 0.28s / 全历史 1696 日 0.24s)

**段级映射 (个股 → 行业):**

| 个股段 | 行业版换成 | 为什么 |
|---|---|---|
| 「财务数据」 | 「📈 行业估值 (PE/PB/市值)」 | 行业指数没财报, 但申万指数自带 PE/PB/总市值/流通市值 |
| 「🏆 行业地位 (龙头判定)」 | 「🏆 行业间地位」+「👑 行业内龙头榜」 | 个股看"我在行业里排第几"; 行业看"我在所有行业里排第几" + "谁是大票谁在涨" |

其余 (MA / 因子历史 / 因子矩阵 / 因子详情 / XGBoost / 数据源) **直接 import 个股 renderer 的
`_section_*` 函数复用** —— 复制一份 = 两边必然漂移。

**linter 要能认出行业报告:**
行业版 section 集合不同 → 报告顶部打 `<!-- report_type: industry -->` 标记,
linter 按标记切到 `INDUSTRY_SECTIONS` 清单 (report_schema.py), 财务段专项检查对行业**跳过**。
不这么做 → 125 份行业报告全部报「缺 ## 财务数据 section」。

**⛔ 入口转发必须用 `os.execvp`, 不能 import + 调用:**
```
python -m tools.batch.t_analyze_all --sw
  → mp.spawn 的子进程会重新 import 父进程的 __main__ 模块
  → 而 tools/batch/t_analyze_all.py **无 `if __name__ == '__main__'` 保护** (见上面第 8 条)
  → 子进程里把整个**个股批量**又跑了一遍 (输出串在一起, 详情页被覆盖)
```
修法: `os.execvp(sys.executable, [sys.executable, "-m", "tools.batch.t_analyze_sw", ...])`
—— 换掉进程后 `__main__` 变成 t_analyze_sw (它**有**保护) → 子进程干净。

**规律:** 任何"从 A 入口转发到 B 脚本"的写法, 只要 B 会开 mp.spawn 池,
就必须**换进程** (exec) 而不是**同进程调用** —— 否则子进程会把 A 的副作用重跑一遍。
根子还是 A 缺 `__main__` 保护; exec 是绕过, 补保护是根治。

**⛔ 行业间排名要跟"全部行业"比, 不能只跟本次跑的子集比:**
单跑 1 个行业时, 如果只把它自己放进比较池 → 它的"行业间排名"永远 1/1 (毫无信息量)。
→ 比较池固定用**全部有 K 线数据的二级行业**, 报告里只取本次这个行业的名次。

**apply when:** 加新的报告维度 (ETF / 行业 / 指数) 时; 任何 mp.spawn + 入口转发的组合;
任何"新报告类型的 section 集合跟现有不同"的场景 (linter / schema 要一起改)。

### 下线一个 report section: 8 处连带 + 产物全量重生成 (2026-11-12)
Type: rule
> **摘要:** 用户要删「MA 均线」段 —— 改 renderer 只是一处, 连带 schema/linter/两个渲染器/
> 产物/文档, 少一处就留下"看起来还在用"的死路径。

**触发场景:** 用户贴了 md 里的 MA 均线表, 说「这个 section 从 md 里面删掉, render 里不需要,
所有的 md 都不需要」。

**连带清单 (这次实际动了 8 处):**
1. **主渲染器** —— `report_renderer.render_report` 模板里的 `## MA 均线` 块 + `_section_ma()` 函数本身
2. **行业渲染器** —— `industry_renderer.render_industry_report` 里的同名块 + 它的 import
   (两个渲染器各自一份, 只删一个 = 另一个还在出)
3. **schema 个股清单** —— `REPORT_SECTIONS` 里的 `ma_indicators` (不删 → linter 报「缺 section」)
4. **schema 行业清单** —— `INDUSTRY_SECTIONS` 里的同一条 (同上)
5. **linter 关键数据检查** —— `KEY_DATA_PATTERNS["MA 表格"]` + 对应的 warning
   (那张表只有 MA 段有 → 删段后必报「未找到 MA 表格」)
6. **产物** —— **356 份 md 全部重生成** (个股 126 + 行业 125 + A→M 105 + 汇总 md)
7. **文档计数** —— CLAUDE.md / SKILL.md 的「8 section」→「7 section」
8. **数据本身别删** —— `RenderData.ma_table` **继续算** (完整度表的 "MA" 行要用),
   只是正文不再单独出这张表 → 「删展示」≠「删计算」

**⚠️ 产物重生成会漏网, 必须复查:**
`grep -l '## MA 均线' docs/**/*.md` 实测漏了 4 份:
- 2 份是**重名副本** (`analyze-600261-阳光照明 1.md`) —— 批量入口按 code 生成规范名,
  重名副本不会被覆盖 → 单独同步内容
- 2 份是 **blowout 里非 M 阶段**的票 —— `t_analyze_all` 只刷新 M 阶段的, 它们不落 md
  → 单独用 `t_analyze_one --output-subdir blowout` 刷
→ **判据: 按"生成入口覆盖了谁"来想, 别假设批量跑一遍 = 全部刷新**。

**教训:**
1. 删 section = renderer + **两个** renderer + 两个 schema 清单 + linter 的 pattern + warning + 产物 + 文档
2. linter 的"关键数据"检查是按**内容特征**匹配的, 删了段就必须删对应检查, 否则 linter 反过来报警
3. 「删展示」≠「删计算」: ma_table 还要算 (完整度表在用), 只是不再单独成段
4. 产物重生成后一定要 `grep` 一遍**全目录**确认没漏网, 别信"批量跑过了"

**apply when:** 任何"删掉报告里的某一段"的需求; 任何 schema 清单增删; 任何批量产物刷新后的一致性复查。

---

### 同一列加档位: 列数不变, 但要改 4 处 + 逐列 diff 验收 (2026-11-13)
Type: rule
> **摘要:** 用户要求「MA20斜率列加 MA5 斜率」+「MA偏离列加 MA200」——
> 两列**各自多一个值**, 列数不变 (23 列) → 别以为"没加列就不用改表头"

**改的 4 处** (跟"加列"同一套, 只是这次列数不变):
1. 表头 `FACTOR_HISTORY_HEADER` (斜率列名 + MA 偏离列名)
2. 行拼接 `_format_factor_row` (cell 拼接顺序必须跟表头一致)
3. 生产侧字段 (`compute_factor_history` 算好塞进行数据, 渲染器只读不算)
4. 文档里的列描述

**列内多值的三个约定** (照这三条做, 不用再问):
| 项 | 做法 | 理由 |
|---|---|---|
| 单位放哪 | **表头标单位** (`MA5/20斜率(%/日)`), cell 只放数值 | cell 里两个值各带 `/日` 会歧义(哪个是/日) |
| 缺失档位 | **用「—」占位, 位置固定** (不跳过) | 跳过会让后面的值往前挪, 4 档变 3 档时**位置含义不明** —— 看的人不知道缺的是哪一档 |
| 箭头 | 每个值各自带 (↗/→/↘), 阈值 ±0.05%/日 | 一个箭头管两个值会丢信息 |

**⛔ 数值口径不许顺手混着改**: 重构斜率计算时发现原代码有 `md != 0` 的防御
(偏离恰好 0 时跳过 —— 偏离 0 是**完全合法**的值, 明显是误加的防御)。
加档位那次**照抄**进新代码 (不改口径 → 全量产物逐字节 diff 无噪音),
把「清掉这个防御」**拆成另一次独立改动**, 单独说明、单独验收。

**2026-11-13 第二次改动 (用户: 「修」) — 清掉 `md != 0` 防御**:
| 项 | 改前 | 改后 |
|---|---|---|
| MA5 斜率占位「—」 | 约 5.2% 的行 | **0**(只剩前 5 行真数据不足) |
| MA20 斜率占位「—」 | 约 1.5% 的行 | **0** |
| 已有斜率数值 | — | **0 行被改动** (只填空, 不改数) |

验收 (逐列 diff 确认「只填空不改数」):
变化行里 `MA5档补值 61 / MA20档补值 13 / 已有数值被改动 0`。
**修复类改动必须证明「老数据一个没动」**, 不然用户分不清是修正还是漂移。

⚠️ 真实除零只发生在 `md == -100` (收盘价为 0), 已由 `ZeroDivisionError` 兜住 ——
所以 `md == 0` 那个防御从来就没起过保护作用, 纯误伤。

**验收 (3 只 + 逐列 diff, 别只看首行)**:
- ① 走该分支 + 数据全的个股 (MA200 有值)
- ② 边界: K 线不足 200 根 (MA200 档缺失)
- ③ 行业指数路径 (数据源不同, arrs 短)
→ **逐列比对**: 把 before/after 每行按列拆开, 确认**只有目标列变**,
其余 21 列逐字节相同; 行数、列数都不变。

**⚠️ `sliding_ma` warm-up 用实际条数做分母**: K 线不足 n 根时,
MA200 = 前 n 根的均价(不是真 200 日均线)。这是**项目既有统一口径**
(ma5/ma20/ma60/ma120 全都这样), 显示层不用额外处理, 但口头跟用户说清这个边界。

**apply when:** 任何"某列再加一个值/再放宽一档"的表格改动; 任何同列多值 cell 的格式化。

**相关代码:**
- `tools/analysis/analysis_result_signals.py` (`ma200_dev` / `ma5_slope` / `_slope_of`)
- `tools/render/report_renderer.py` (`FACTOR_HISTORY_HEADER` + `_format_factor_row`)

---

### 26. 报告里的分数必须能在报告里对上账 (2026-11-14)

**现象**: `000688 科创50` 报告写「当前阶段: Accumulation (score=6)」, 但「Accumulation 累积」AND 门表只列了 **3 条**条件
(base_low / MA 胶着 / 量能萎缩) —— 3 分怎么变成 6 分? 用户指出「不是还有两个条件吗, 要始终显示出来」。

**根因**: 生产侧累积打分是 **3 + 2 + 1**:

| 分 | 条件 | 生产侧位置 |
|---|---|---|
| +3 | AND 门全中 (base_low + ma_gap + volume_dry) | `stage_factor.py` 累积打分块 |
| **+2** | **有 ≥1 个 Spring/LPS/EVR** | 同上 —— **只活在打分里, 从没进过报告** |
| **+1** | **dev_ma20 < 5% 且 dev_ma60 < 0%** | 同上 —— **只活在打分里, 从没进过报告** |

渲染层只显示 AND 门 3 条 → 分数对不上账。
⚠️ **git 全历史查无这两个条件的渲染记录** (`git log -S` 无命中) ——
所以这不是"被改掉", 是**一直没做**。「用户记得改过」要用 `git log -S` 验证, 别默认是回归。

**改法 (三处, 缺一不可)**:
1. **生产侧**: 两个条件抽成具名标志下沉到 `accum_detail`
   (`event_bonus_ok` / `short_ma_bonus_ok`) —— 渲染器**直接读, 不自己复刻** (同 2026-11-03 教训)。
2. **渲染侧**: AND 门表里加 2 行, **无条件渲染** (不管当前是不是 Accumulation 阶段) + 一行「得分构成」说明。
3. **满足列必须区分**: 「✅ (严格门已计入)」vs「✅ (条件成立, 严格门未过 → 未计分)」。
   两种情况都只显示 ✅ → 读者会以为 3+2+1=6, 实际 score 只有 1 分 (弱信号路径), 反而更困惑。

**验收 (3 只 + 逐字节 diff)**:
① 走该分支 `000688` (pass_all=True, score=6) · ② 不走该分支 `002475` (pass_all=False, score=1)
· ③ 非 Accumulation 阶段 `600261` (Markup) → 三份都**只增 8 行、删 0 行**, 其余逐字节相同。

**铁律**: **报告里出现的任何分数/等级, 必须能在同一份报告里找到完整算式。**
只显示"部分条件"等于告诉读者规则就这么多 —— 分数却对不上, 报告就在说谎。

**apply when**: 任何"分数由多项加权得出"的渲染; 任何"用户说某个条件不见了"的排查
(先 `git log -S` 确认它是**从来没存在过**还是**被删了**, 两个结论对应完全不同的修法)。

---

### 27. 判定明细**不能按阶段条件渲染** —— 「判定透明度」要全票一致 (2026-11-14)

**现象**: 用户看 603014 威高血净 (当前阶段 **Markup**) 的报告, 找不到「Accumulation 累积」段里的
**弱信号路径 A OR B OR C** 表, 问「我要的是这个东西, 好像还是没看到呀」。

**根因**: 整块被 `if stage == "Accumulation":` 包着 —— **只有最终阶段是 Accumulation 的票才渲染**。
于是:
- 当前阶段 = Markup / Distribution / ? 的票 → **完全看不到** Accumulation 的评分构成
- 读者无从知道「Accumulation 这分从哪来、为什么最后不是它」
- 同一个报告里, **不同阶段的「判定透明度」不一致**

> ⚠️ 2026-11-08 那次只把条件从 `stage=="Accumulation" and not pass_all and score>0`
> 收窄到 `stage=="Accumulation"` —— 改的是「pass_all 时也给分」的另一半, **stage 这道门一直留着**。
> 用户说的「要始终显示出来」指的是**跨阶段也显示**, 当时理解成了「同一阶段内始终显示」→ 改错方向。

**改法**:
1. 整块从 `if stage == "Accumulation"` 里**提出来**, 提到函数层 → **无条件渲染**。
2. **两个块都无条件渲染**: ① 弱信号路径 A/B/C 表 ② fallback2 → Accumulation 分支表
   (原来二选一, 现在各出各的 —— fallback2 表加「本次状态」列: 「✅ 本票走的就是这条」/「⬜ 未走」)。
3. **文案按场景自适应** (同一个 `stage` 变量, 4 种说法):
   - stage==Accumulation + pass_all → 「✅ 严格 AND 门通过 …」
   - stage==Accumulation + !pass_all → 「⚠️ 严格 AND 门未通过, 但仍判 Accumulation …」
   - stage!=Accumulation + pass_all → 「ℹ️ 当前阶段是 **X** —— 下面是 Accumulation 的评分构成 (参考) …」
   - stage!=Accumulation + !pass_all → 同上 + 补一句「本票最终阶段是 X, 按三阶段得分高者取」
4. 「实际命中分支」三态: pass_all → 「—」/ 命中 → 「X」/ 三条都不成立 → 「— (Accumulation 这一分没拿到)」
   (原来只有两态, 弱信号全不成立时会被渲染成「得分来自 — 条」)。

**验收**: 603014 (Markup) + 000688 (Accumulation 严格门, 且周线段 stage=?) → 两份都是
**只增 34 行、删 0 行**, 既有内容一行未动; verify fast 5/5。

**铁律**: **判定明细的可见性不能跟着最终阶段走。**
「为什么不是这个阶段」和「这个阶段为什么没中」是读者必问的两个问题, 两个都得看得见。

**apply when**: 任何"判定明细 / 评分构成 / 条件表"的渲染; 任何用户说"某个表我没看到"的排查
—— 先查它是不是被某个 `if stage == ...` 之类的**阶段条件**挡住了。

---

### 28. 「本次没命中」≠「目录不用刷」—— 提前 return 会让整个目录停摆 (2026-11-14)

**现象**: 全量刷新跑完, ETF 目录 18 份详报**一份没动**(mtime 还停在前一天)。
ETF 扫描日志停在 `原始命中 0 只 / 去重后 0 只 / (无命中)` —— 后面没有任何刷新动作。

**根因**: `etf_wyckoff_a2m_scan.py` 里:
```python
if not reps:
    print("\n  (无命中)")
    return 0          # ← 提前返回, 跳过了后面的「留档刷新」
```
**「留档」(曾命中过, 本次没命中) 的刷新逻辑在 `_run_reports()` 里, 它本来完全支持 `reps=[]`**
(只跑 C 类 stale 任务) —— 但提前 return 让它根本走不到。

**后果**: 目录里 18 份全是留档 → **只要某一次扫描没命中, 整个目录就永远停在旧数据上**,
而且日志完全正常 (rc=0), 看日志根本发现不了。

**改法**: 提前 return 之前, 先刷已存在的留档:
```python
if not reps:
    print("\n  (无命中)")
    if not args.no_full_report:
        _existing = scan_existing_reports(ROOT / "docs" / args.report_subdir)
        if _existing:
            _run_reports([], {h["code"] for h in hits}, args.report_subdir, _existing, ...)
    return 0
```
> ⚠️ **股票版 `wyckoff_a2m_scan.py` 没有这个提前 return** —— 只有 ETF 版有。两个扫描器要一起审。

**验收**: 重跑 ETF 扫描 → `C. 历史留档 18 只 [会刷新数据]` → `详报完成 18/18` → 因子历史到 20261113。

**铁律**: **「本次没命中」只代表不新增, 不代表不刷新。**
任何 `if not <命中集>: return` 的提前退出, 都要先问一句「目录里已有的留档谁刷」。

**apply when**: 任何带「留档 / stale 刷新」语义的扫描器; 任何"跑完了但文件 mtime 没变"的排查。

---

### 29. 「汇总 md」和「详报」是两条独立的写出路径 —— 修了一条不会带出另一条 (2026-11-14)

**根因**: 第 28 条修了 ETF 扫描器的**详报**停摆 (`if not reps: return` 前先刷留档),
但**汇总 md** 的写出 `_write_md(...)` 写在**同一个 `if not reps:` 块的后面** ——
早退照样把它跳过了。

**后果**: `docs/etf-wyckoff-a2m/` 里 18 份详报刷到了 20261113,
但 `docs/etf-wyckoff-a2m.md` (汇总) 还停在 **20261112** → 同一次刷新, 两个产物两个时点,
看目录以为全刷了, 实际漏一份。

**改法**: 汇总 md 的写出**提到早退之前**, 并且 `last_date` 在 0 命中时回退到
**实际扫描到的数据末日** (从 `klines` 里取 max trade_date), 而不是 `default="—"`:
```python
_scan_dates = [str(r.get("trade_date") or "").replace("-", "")[:8]
               for rows in klines.values() for r in rows]
scan_date = max([d for d in _scan_dates if d], default="—")
last_date = max((h["last_date"] for h in reps), default=scan_date)
if not args.no_md:
    out = _write_md(reps, details, hits, scanned, len(candidate_ts), elapsed, ...)
```
> ⚠️ 股票版 `wyckoff_a2m_scan.py` 的汇总写在 `if hits:` **之外**, 0 命中也写 —— ETF 版要对齐这个结构。

**验收**: 重跑 ETF 扫描 → 日志出现 `📄 汇总: ...` **且** `(无命中)` → 汇总 md 头部
`数据日期: 20261113 | 命中: 0 只` → **18 份详报 md5 逐字节不变** (证明只动汇总, 判定零漂移)。

**铁律**: **改「刷新链」时, 一个扫描器至少有 2 条独立写出路径 (汇总 md + 逐只详报),
每条都要单独验。** 只验详报会漏汇总。

**apply when**: 任何扫描器/批处理脚本的「产物写出」环节; 任何"目录刷了但汇总还是旧的"的排查。

---

### 30. 「实际」列要公式 + 代入值 + 结果 —— 每张判定表都得有 (2026-11-16)

**现象**: 用户看 600009 上海机场 报告的「**Fallback 路径 2**」表, 「实际」列只有裸值
(`slope_60 = +6.40%`), 问「这里没有 实际 (公式 + 代入值 + 结果) 呀」。

**根因**: 2026-11-08 那次只给 **Accumulation 的两张表**补了公式三段式 (`_cell()` 助手),
**同一段里的其它判定表没跟上**:
| 表 | 改之前长什么样 |
|---|---|
| Accumulation 弱信号 A/B/C | ✅ 三段式 (有 `_cell()`) |
| Accumulation fallback2 分支 | ✅ 三段式 |
| **fallback1 (4 项 AND 门)** | ⚠️ 行内展开 `(p/closes[i-60]-1)*100 = (24.60/23.12-1)*100 = +6.40%` |
| **fallback2 路径 2** | ❌ 只有裸值 `slope_60 = +6.40%` |

**改法**: fallback2 路径 2 表改用同一套 `_cell()` 三段式:
- 入口 (abs 口径): `_c_slope_abs` + `(需 >5)`
- 趋势分支: ① `_c_trend_raw` ② `_c_slope_raw`, 分别带 `(需 >5)` / `(需 <-5)`
- sub-event: `len(active_sub_events)`=N (事件名列表) (需 ≥1)
- 表头同步改成「实际 (公式 + 代入值 + 结果)」

**验收** (改共享渲染器 → 跑 3 只 + 逐字节 diff):
| 样本 | 覆盖分支 | diff |
|---|---|---|
| 600009 上海机场 | 走该分支 (fallback2 → Markup) | 只改 4 行 (日线段 + 周线段各一次) |
| 000333 美的集团 | 不走 (主路径 score=2) | 同上 |
| 301101 明月镜片 | 边界 (阶段 '?', fb2_base_unresolved) | 同上 |

其余内容**零漂移**; report_linter 4 份 100% 完整度 0 警告; verify fast 5/5。

**铁律**: **「实际」列的信息层级要全表统一** —— 只要有一张判定表停在裸值, 读者就会问
「这个数是哪来的」。改的时候要**把同一段里所有判定表一起扫一遍**, 别只改用户指的那一张。

**apply when**: 任何「条件 / 阈值 / 实际 / 满足」四列表; 任何用户说「这里没有公式」的反馈。

**相关代码:**
- `tools/render/report_renderer.py::_wy_criteria_md` (`_cell()` / `_c_slope_raw` / `_c_trend_raw` / `_c_slope_abs`)

---

### 31. 因子历史表加「资金流」2 列 (2026-11-19)

**用户需求**: 「我想在历史因子显示最近几天是不是有资金进来, 进来了多少, 比如最近有很多资金进来来,
估计才会涨, 对吧, 怎么看有多少资金进来呢」

**落地** (因子历史表 23 → 25 列):
| 列 | 含义 | 位置 |
|---|---|---|
| **资金流(5日)** | 近 5 个交易日**净流入累计** (亿元, 带符号) | 「行业子事件(日/周)」之后、「RSI6」之前 (2026-11-19 用户定调) |
| **资金流占比** | 近 5 日净流入 ÷ 近 5 日成交额 (%) | 紧跟其后 |

⚠️ **为什么绝对额和占比都要**:
- 绝对额 (亿元) = 「进来多少」→ 用户要的直观数字
- 占比 (%) = **跨票可比** (10 亿小票进 5000 万 ≠ 2000 亿大票进 5000 万)
  → 绝对额不能横向比较, 占比才是「资金进场力度」

⚠️ **单位坑 (最容易错)**: moneyflow 的 amount 系列是**万元**, daily.amount 是**千元** (差 10 倍)
→ 占比% = net(万元) × 10 / 成交额(千元)
→ 已抽成唯一出口 `store.moneyflow_ratio_pct()` (单测锁住, 别再各写各的换算)

**分层**: store 读 (`batch_load_moneyflow`, 1 票 1 次 SQL ≈ 6ms, 跟 daily_basic 同款)
→ 计算层 (`compute_factor_history` 出 `moneyflow_net_5d` / `moneyflow_ratio_5d`)
→ 渲染层 (只读不算, 跟威科夫 3 列同规矩)

**验证**: 3 只票 (走分支/普通/次新) × 120 行 → header 25 列 / **0 错位** / 资金流列 100% 有值;
另手工核对 002371 20261118 窗口 = 26031−31017−26389+12507+19193 = +325 万 = +0.03亿, 占比 0.01% ✅

**apply when:** 任何往因子历史表加列的改动 (**列数必须 header/sep/行 三处一致, 否则 GFM 表格不渲染**);
任何跨数据源拼指标的改动 (**单位必须收敛到单一出口函数**)。

### 32. 因子历史表再加「成交额放大率」列 (2026-11-19)

**用户拍板**: 资金流 2 列保留做「资金结构观察」, **新增**一列「成交额放大率」。

**口径**: 前 20 个交易日累计成交额 ÷ **再前** 20 个交易日累计成交额 (两个窗口都不含信号日)
- \>1 = 资金参与度在放大, <1 = 在萎缩
- 渲染: 🟢≥1.3× / 🔴<0.8× / 其余原样, 3 位小数

**为什么是它** (2026-11-19 横评 6 个「资金/参与度」候选, 12,566 笔 A→M 事件剔除大涨日):

| 候选 | Q1(最冷) | Q2 | Q3 | Q4 | Q5(最热) | 单调 |
|---|---|---|---|---|---|---|
| 净流入占成交额 (moneyflow 净额) | 58.1% | 54.8% | 57.1% | 55.7% | 57.9% | ✗ |
| 主力买入额占成交额 | 57.9% | 58.5% | 56.6% | 54.8% | 55.8% | 反向 |
| 主力买入额放量倍数 | 59.7% | 55.6% | 56.8% | 57.6% | 53.9% | ✗ |
| 成交额放量倍数 (信号日/前20日均) | 58.8% | 56.8% | 55.9% | 56.7% | 55.3% | 反向 |
| **成交额放大率 (前20日/再前20日)** | 55.1% | 55.8% | 57.5% | 56.1% | **59.1%** | ✅ **升** |
| 换手率 | 57.1% | 58.2% | 57.4% | 57.9% | 53.0% | ✗ |

**反直觉的点**: 「信号日单日放量」反而差 (Q1 最好 Q5 最差), 「20 日持续放量」才好
→ 单日冲量 = 情绪高潮/派发/假突破; 持续温和放量 = 资金在建仓

⚠️ **只展示, 不进任何判定**:
1. 它是我在 **6 个候选里挑出来的最优** → **多重比较偏差**, 显著性要打折
2. 绝对收益, **没扣组内基准** (A→M 组内超额本来是负的)
3. **未做样本外验证** → 不是定论, 要等 walk-forward 复核

**踩坑**: `rows` 的索引 ≠ `dates` 的索引 (循环里 `continue` 掉无 result 的日期)
→ 必须用 **date → dates 索引** 查表, 不能直接 `enumerate(rows)` 当 K 线下标用。

**验证**: 002371 20261118 手算 1.327× / 20261117 1.302× / 20261116 1.275× ↔ 报告 🟢1.33× / 🟢1.30× / 1.27× ✅

**apply when:** 任何「该看哪个量」的取舍 (**钱进没进来要看成交额, moneyflow 净额是方向不是总量**);
任何多候选横评 (**必须交代挑了几个、是否多重比较、是否样本外验证**)。

### 33. 列序调整: 资金流 3 列前移到「行业子事件」与「RSI6」之间 (2026-11-19)

**用户要求**: 「资金流(5日) / 资金流占比 / 成交额放大率 这三列要往前面移,
放在行业子事件(日/周) 和 RSI6 中间」

**改前**: … 行业子事件(日/周) | RSI6 | MACD | … | 量比 | **资金流(5日) | 资金流占比 | 成交额放大率** | MA斜率 | …
**改后**: … 行业子事件(日/周) | **资金流(5日) | 资金流占比 | 成交额放大率** | RSI6 | MACD | … | 量比 | MA斜率 | …

**改列序要同步改 2 处** (漏一处就表格错位):
1. `FACTOR_HISTORY_HEADER` (列名串)
2. `_format_factor_row` 的 `line` 拼接 (值串)
3. `FACTOR_HISTORY_SEP` **不用改** —— 它是 `header.count("|") - 1` 自动算的

**单测要一起改**: 位置断言(按列名 index 比较)会跟着 header 变 → 改列序必须同步改断言,
否则测试**会正确地失败**(这正是它该做的)。

**验证**: 002371 重生成 → 表头 26 列, 列序 … 行业子事件 | +3.61亿 | +1.11% | 🟢1.37× + | 🟠75 | 🟢+10.63 | … ✅

**apply when:** 任何因子历史表**列序**调整 (**header + line 两处 + sep 自动 + 单测断言**);
任何表格列增删 (别忘 sep 是自动算的, 但 line 拼接是手写的)。

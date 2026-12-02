# 数据同步 / tushare / parquet 落盘

> 本文件是 `handbook/project-lessons.md` 的主题分册 (02-data-sync.md)。
> 索引 (全 47 条一句话摘要) 见 [`handbook/lessons/README.md`](README.md)。
> 用法: **grep 查**, 不用通读 —— 提到具体话题先在这里搜关键词。

---


### tushare 限频实测: 账号 ≥200/分, doc_id=328 的 "30/分" 对本账号不成立 (2026-11-03)
Type: fact
> **摘要:** 本账号限频 ≥200/分, doc_id=328 写的 "30/分" 对本账号不成立

**实测 680 次调用, 峰值 196/分, 零限频。** (探针脚本已清理, 结论保留在本条)

| 轮次 | 目标速率 | 调用数 | 成功 | 空 | 限频 |
|---|---|---|---|---|---|
| 1 | 120/分 | 120 | 96 | 24 | ❌ |
| 2 | 196/分 | 300 | 270 | 30 | ❌ |
| 3 | 142/分 | 260 | 260 | 0 | ❌ |

**官方文档自相矛盾 (必须实测, 不能查文档下结论)**:
- `doc_id=328` (stk_factor_pro 接口页): "5000积分每分钟可以请求**30**次, 8000积分以上每分钟500次"
- `doc_id=290` (积分频次对应表): 2000以上 → **200**次/分; 5000以上 → 500次/分
- → 本账号按 doc_id=290 的 **200/分** 档, **不是** doc_id=328 说的 30/分

**返空 ≠ 限流 (重要)**:
- 0 行响应 **100% 由日历决定** (非交易日)。用 trade_cal (`is_open` 是 **int64**, 不是字符串, 用 `== 1` 过滤) 交叉核对 + 本地 parquet 对照, 逐条一致。
- 同一日期重复调 10 次稳定返 0; fields 数量 (4 字段 vs 生产 17 字段) 无关。
- **限流从不表现为返空, 而是抛异常**, msg 含 "每分钟最多"/"访问频率"/"2002"。

**旁证**:
- `tushare.py:198` 已有旧结论「5000 积分档不限流」(2026-09-04, 用户原话「现在还需要个毛的retry」) —— 但 `sync.py:375` 的 sleep 2.0s 一直没跟着改。
- 全项目其它 tushare 调用点早就用 0.15~0.3s (store.py:525/546/613, eps.py:233, sync.py:235) = 200~400/分, **只有 stk_factor_pro 一处用 2.0s, 是孤例**。

**时间账** (单次调用 ≈0.7s, 5570 行): sleep 2.0→0.3s, 日常增量 15 天只省 **0.4 分钟**; 真正价值在 **force 全量重拉 330 天: 14.85 → 5.50 分钟**。

**apply when:** 任何 tushare 限频/调参讨论。结论: sleep 2.0s → **0.3s** (留 1.5x 余量, 与其它调用点一致), 不建议再低。注释里**不要引用 doc_id=328 的 30/分**。
结果存档 `docs/eval/tushare-rate-limit-20261103.txt`。

### tushare 返空的第三种原因: 交易日盘前 (2026-11-04 实测补充)
Type: fact
> **摘要:** 交易日盘前返空 —— 返空不一定是限频, 先看是不是盘前

**补充/修正** memory 里「返空 100% 由日历决定 (非交易日)」的说法 —— 那条只在**收盘后**成立。

2026-11-04 08:24 (周三, 交易日, 盘前 2 小时) 跑 `/t-sync-data`:
- `--auto` 检测 stale: --kline / --stk_factor / --etf 需跑, --stock_basic / --financials 跳过
- 补 20261104: `daily` / `index_daily` / `stk_factor_pro` / `fund_daily` **全部返空**
- `trade_cal` 交叉核对: `20261104 is_open=1` (交易日, 非节假日)

**→ 交易日 + 盘前也会返空**, 因为 tushare 日线要**收盘后**才有当日数据。
A 股 9:30 开盘 / 15:00 收盘 → **15:00 前拉当日日线必返空**, 与限流无关。

**返空的三种原因 (排查顺序)**:
1. **盘前** (交易日 15:00 前) → 正常, 等收盘后再跑
2. **非交易日** (用 `trade_cal` `is_open==1` 核对, 注意是 int64 不是字符串) → 正常, skip
3. **限流** → **从不是返空, 是抛异常** (msg 含 "每分钟最多"/"访问频率"/"2002")

**apply when:** 看到 sync 报 "返空 (待确认原因, 不 retry)" 时, 先判断是不是盘前。
`sync.py` 已有 `状态: EMPTY, 可能是节假日` 的提示语, 但**盘前场景也会印这句**, 容易误判成节假日。

### stk_factor_pro 比日线更晚: 盘后 1.5 小时仍返空 (2026-11-04 16:39 实测)
Type: fact
> **摘要:** 盘后 1.5 小时仍返空, 别急着判失败

**盘后 ≠ 全部接口都有当日数据。** 各接口当日数据发布时刻不同, 别用「已收盘」推断一定能拉到。

2026-11-04 16:39 (周三, 交易日, 收盘后 1h39m) 跑 `/t-sync-data`:
| 接口 | 当日 (20261104) | 结论 |
|---|---|---|
| `daily` (K线) | ✅ 5572 只 | 收盘后即可用 |
| `index_daily` | ✅ 3 个指数 | 收盘后即可用 |
| `fund_daily` (ETF) | ✅ 2201 只 | 收盘后即可用 |
| `stk_factor_pro` | ❌ **返空 (调 2 次都空)** | **比日线晚, T+1 才有** |

本地 stk_factor parquet 最近交易日 = 20261030 / 20261102 / 20261103, **20261104 缺失**,
即每个交易日都只有 T-1 —— 稳定的 1 天滞后, 不是异常。

**与代码里的既有认知一致**: `tools/storage/store.py:836` 注释
「不能用 `_latest_trade_date`, 今天 (盘后) stk_factor_pro 还没出」。

**apply when:** sync 报 `stk_factor_pro 返空` 而 daily 正常 → **正常, 不要 retry、不要 force 重拉**。
等次日 `--auto` 会自动补上 (续跑机制: done_dates 存在 parquet metadata, 断点续拉)。
只有「连续多天都缺」才值得查。

**token 读取**: `tools/storage/sources/tushare.py` 从 `os.environ["TUSHARE_TOKEN"]` 读,
在 `.env` (不入 git)。手动调 tushare 接口时必须先 `load_dotenv('.env')`, 否则报「您的token不对」。

### stk_factor resume 按 trade_date 记进度 → 深市代码永久缺失 (2026-11-02 实测, 已修 51e48d5 + b6ade5b)
Type: bug
> **摘要:** 按 trade_date 记进度会让深市代码**永久缺失** (已修 51e48d5 + b6ade5b)

**症状:** 11-02 深市 7 只 (001219/002415/002683/002690/300357/301101/301109) 的 `stk_factor` 停在 **20261030**, 沪市 4 只是 11-02。
→ `ctx.market_cap_yi` 用的是 10-30 收盘价算的市值, PE 也是 10-30 口径。

**根因 (`tools/storage/sync.py::action_stk_factor`):**
1. `get_stk_factor_by_date(d)` 一次返**全市场**某一天所有代码
2. `done.add(d)` 只按 **trade_date** 记进度, 不按 code 记
3. 所以某天 Tushare 只先发沪市时, 该日期被标成"已完成", **深市代码永远补不上** (除非 `--force` 全量重拉)
4. 续跑还会显示荒谬数字: `已完成 1168 个 trade_date (从 parquet metadata)` vs `总交易日 325` —— 1168 是 5 个季度的日期并集, 但 `len(done)` 没去重跨季重复

**实测 11-02 Tushare 侧:** 全市场只返 **2504 行** (沪1904/深246/北354), 深市持仓全部缺。
按 `ts_code + trade_date` 单查也返 `EMPTY` (status=EMPTY, 不 retry) —— 上游确实没发, 不是我们漏拉。
**这是上游发布节奏问题, 不是本地 bug; 但本地 resume 逻辑让它变成永久性缺失。**

**绕过办法 (已用于持仓汇总):** 总股本取 `stk_factor` 最新值的 `total_share` (单位 **万股**, 不是亿股),
乘 K 线 11-02 收盘价 → 市值(亿) = `total_share * 10000 * close / 1e8`。
实测 001219 = 42.8亿 (之前用 10-30 口径算成 38.9亿, 差 10%)。

**apply when:** 任何用 `ctx.market_cap_yi` / 详报 PE 的场景 —— 先查该股 `stk_factor` 的 `trade_date` 是不是最新交易日。
修法方向: `done` 应该记 `(trade_date, ts_code)` 或者按 code 维度校验行数, 而不是按日期。

### stk_factor 写盘覆盖丢数据 bug (2026-10-14 固化)
Type: rule
> **摘要:** 写盘必须**合并**不能覆盖, 否则把没拉到的票数据抹掉

**bug:** `caches/stk_factor_history.py::write_stk_factor_quarter()` 写盘时只写 rows 参数内容, 没合并旧 parquet. 每次 sync 覆盖历史 done 数据.

**触发场景:**
- 某次 sync 只拉了 1 天 (e.g. 10/13) → 写 2026Q4.parquet 时覆盖之前的 10/8 10/9 10/12 数据
- 注释说"修 bug: 先读旧 parquet metadata, 避免覆盖历史 done_dates" — **只修了 done_dates 状态, 没修 rows 数据**
- md 渲染时拿不到 stk_factor, 历史 PE 列显示 "—"

**修法 (2026-10-14 已修):** write_stk_factor_quarter 内部读旧 rows → 合并新 rows → drop_duplicates → 写回. append 语义 (合并旧 rows 再写回, 不直接覆盖).

**修复验证:** 手动补 4 天 stk_factor (10/8/9/12/13) → 22237 行, sync 再跑一次不覆盖, md PE 列 4 个值齐.

**apply when:** 任何按 trade_date 增量同步、按季落盘的写入函数. 必须先读旧 rows 合并再写, 不能直接覆盖. 静态扫描: `grep -n "write_table\|pq.write" tools/storage/caches/*.py` 看是不是覆盖写.

### financials 季报拉不到数据的 3 个叠加 bug (2026-11-02 修)
Type: bug
> **摘要:** 3 个 bug 叠加导致季报拉不到, 已修 (2026-11-02)

**症状:** `sync --status` 显示 `financials: 最新 2026Q3 | 5580 只 (0 ok / 5580 skip)`,
但 Tushare `fina_indicator_vip period=20260930` 实测返 **6699 行**。该季永远拉不到数据。

**根因 (3 个叠加, 前一个掩盖后一个):**

1. **stale 检测 KeyError 被静默吞掉 (最致命, 一直存在)**
   `sync.py::detect_stale_flags` 里 `q = q_label[5:]` 取到 `"3"`, 但字典 key 写的是 `"Q1"/"Q3"`
   → `KeyError` → 被外层 `except Exception: pass` 吞掉
   → **financials 的 stale 检测从来没生效过** (不止 Q3, 一直是死的)
   修: key 改 `"1"/"2"/"3"/"4"` + 解析失败显式 raise; except 改保守标 stale + 打警告

2. **文件存在但 0 行 ok 不算 stale**
   原来只看"最新季 parquet 文件存不存在"。全 skip 时文件仍存在 (只有 5 列骨架), 所以永不标 stale。
   修: 加 `_financials_ok_count(file)` — 最新季 ok 行数 == 0 → 标 stale

3. **skip 被当"永久无数据"**
   `store.py::sync_financials` 里 `fetch_status=='skip'` 一律 continue。
   但季报是**陆续披露**的 —— 10/23 跑 Q3 时报告还没出齐 → VIP 返空 → 全标 skip;
   之后报告陆续发布 (截止 10/31), 但 skip 被当永久 → 永远不重拉。
   修: 新增 `store.py::_past_disclosure_deadline(period, buffer_days=15)`
   (Q1=4/30, Q2=8/31, Q3=10/31, Q4=次年4/30)。
   **只有过了截止日 + 15 天缓冲, skip 才算"定稿, 永久不拉"; 窗口内 → 重试。**

**修复后:** 2026Q3 → 5571 ok / 9 skip / 0 失败 (112 列)。剩余 9 个 = Q3 未披露新股 (Q2 同为 10 个, 正常)。

**apply when:** 任何"某季财报 0 数据 / 全 skip"的排查。**排查手法:**
```sql
SELECT fetch_status, count(*) FROM read_parquet('data/history/financials/YYYYQN.parquet') GROUP BY 1
```
全 skip + 列数只有 5 (ts_code/code/end_date/industry/fetch_status) = 骨架没填上, 说明 API 当时返空。
**通用教训:** `except Exception: pass` 吞掉 KeyError → 整个检测函数静默失效。stale 检测里的异常必须"保守标 stale + 打警告"。

### EPS parquet 并发写损坏 bug (2026-10-28 修)
Type: bug
> **摘要:** 并发写 parquet 会写坏 —— 串行写 + 原子替换

**症状:** `/t-wyckoff-a2m --report-top 20 --workers 8` 跑完 10 只, 详报只生成 7 份, 3 只报:
`OSError: Could not open Parquet input source '<Buffer>': Couldn't deserialize thrift: don't know what type:`

**根因 (两个叠加):**
1. `tools/storage/caches/eps.py::write_eps` 是 **read-modify-write** (读全表 → 删旧 code → concat → 写全表).
   多进程 (mp.spawn, workers=8) 并发时: A 读完 → B 读完 → A 写 → B 写 → **B 的版本丢了 A 拉的数据**.
2. `_write_all` 用 `df.to_parquet(EPS_FILE)` **直接写目标文件** (非原子).
   一个进程写到一半, 另一个进程在 `get_eps` 里读 → 拿到半个文件 → parquet footer/thrift 解析失败.

**修法 (已落地):**
- `write_eps` 加锁: 进程内 `threading.Lock` + 跨进程 `fcntl.flock` (锁文件 `data/history/eps/.eps_consensus.lock`)
- `_write_all` 改原子写: `tempfile.mkstemp(dir=EPS_DIR)` → `df.to_parquet(tmp)` → `os.replace(tmp, EPS_FILE)`
- `_read_all` 加容错: 读失败 (损坏) → 备份坏文件到 `.parquet.corrupt-<ts>` + 当空表返回, 让 write_eps 能重建

**apply when:** 任何"单文件全表 + upsert"模式的 cache (eps / stk_factor)。多进程 batch 跑详报时这些 cache 会被并发写。
**排查手法:** 详报批量跑完数量对不上 → 先查 `data/history/*/ *.parquet` 能否被 duckdb 读 (`read_parquet` 报 thrift 错 = 文件损坏)。

### 季度切换的字典硬编码陷阱 (2026-10-14 固化, 防再翻车)
Type: rule
> **摘要:** 季度文件名**别硬编码**, 动态取最近 N 个 (季度切换会静默失效)

**铁律:** 业务运行时 (sync / backtest / batch) 永远不要硬编码 "2025Q3" / "2026Q2" / "20250825" / "20260901" 这类季度/日期字符串, 用 `caches/quarter_utils.py` 里 3 个工具函数动态算:

1. **`_quarter_of(date_str) -> "YYYYQN"`** — 任意 YYYYMMDD → 季度
   - 例: 财报落盘日 "20260630" → "2026Q2"
2. **`quarters_since(start, end) -> list[str]`** — 区间所有季度
   - 例: backtest 5 年窗口, sync 字典初始化
3. **`latest_disclosed_quarter(dir="data/history/financials") -> "YYYYQN" | None`** — 已落盘最新季
   - **区别 _quarter_of(today)**: 10/14 时 today=2026Q4 但 Q3 财报 10/15 才披露, 所以 latest_disclosed=2026Q3
   - 用在: 业绩过滤 / 回测 end 边界 (不要用 _quarter_of(today) 拿当季)

**反例 (今天 2026-10-14):**
- `quarter_data = {q: [] for q in ["2025Q3", ..., "2026Q3"]}` → Q4 首日 KeyError
- rsi6_tech_scan 硬编码 `"2026Q2"` → Q3 财报落盘后用过时数据 (2026-11-04 该脚本已随 rsi6 家族下线, 教训保留: **任何"业务运行时"写死季度/日期都要动态算**)
- argparse default "2021Q2"/"2026Q2" → 跨年失效
- 手拼 `f"blowout-{latest_q[:4]}Q{...}"` → 跨年错位
- 月份→季度字典 `{"03":"Q1"..."12":"Q4"}` → 重复实现 _quarter_of

**已修 (11 处, 2026-10-14):**
- sync.py (4 处 quarter_data/quarter_done)
- rsi6_tech_scan (2 处 2026Q2 / glob pattern) (2026-11-04 该脚本已下线)
- finance_earnings_blowout / finance_roc_ey (2 处手拼)
- btf/runner + __init__ + run_1year (3 处 start/end default)
- backfill_roc_ey_cache / backtest_blowout / blowout_backtest_v630 (3 处 default)
- rsi6_backtest_history (2 处 default) (2026-11-04 该脚本已下线)

**P2 例外 (历史回测语料, 故意写死):**
- `backtest_roc_ey.py:48` REBALANCE_DATES (9 个季调仓日)
- `backtest_roc_ey_filters.py:31` 同
- `rsi6_backtest.py:158` YOY_HISTORY_START = '20240101' (2026-11-04 该脚本已下线)
- 这 3 处已加注释"故意写死, 别动", 新一轮回测需人工追加

**apply when:** 任何"业务运行时"写死季度/日期, 立即改动态算. 历史回测语料不动, 加注释.

### 删物理列: 做成幂等自动迁移, 别写一次性脚本 (2026-11-06)
Type: rule
> **摘要:** DROP COLUMN 这类 schema 变更要写在**拥有 schema 的模块**的 `_init()` 里当幂等迁移, 一次性脚本跑完就没了

**触发场景:** `data/analysis_cache.db` 30 列里躺着 5 个死列 (`obv`/`obv5`/`obv_trend`
10-27 删 OBV 时留的 + `peg`/`dcf_l` 11-02 删 PEG/DCF 时留的), 275 万行全是死重量。
代码早已不写不读, 物理列还在 → 白占空间 + 给未来某个 query 挖坑。

**为什么写进 `_init()` 而不是一次性脚本:**
- `tools/storage/caches/analysis.py` 已经在用 `_init()` 做 ADD COLUMN 迁移 —— 同一个地方
- 幂等 (`PRAGMA table_info` 查了才 DROP) → 新库/老库/别的机器的库跑一遍就对
- 一次性脚本跑完就没人再跑, 新 clone 的库还是 30 列
- 项目规矩「写盘唯一路径走 storage」: schema 变更属于 storage 层的活, 不该散在别处

**关键: DROP 前先对账, 别凭印象**
```
live db 30 列 vs 代码声明 25 列 → 差集精确 = ['obv','obv5','obv_trend','peg','dcf_l']
```
`CREATE TABLE` 里早就没这 5 列了 (它们是 ALTER 加上去又被代码遗忘的历史遗留),
**光看 schema 代码发现不了** —— 必须拿 live db 的 `PRAGMA table_info` 做差集。

**ALTER TABLE DROP COLUMN 会把文件撑大** (重写整表): 实测 494MB → 524MB,
DROP 完**必须再 VACUUM** 才收回 (最终 442MB)。SQLite ≥ 3.35 才支持 DROP COLUMN
(本机 3.50.4 ✅)。

**动用户库前先备份:** `VACUUM INTO '备份路径'` (3s 出 447MB 紧凑副本, 比 cp 快且不留碎片)。

**apply when:** 任何"代码早就不写不读的列还留在 db 里"。先对账 → 备份 → 幂等迁移 → VACUUM → 验行数不变。

### 候选池退场 = 直接删; 改契约 = 改代码 + 清数据 (2026-11-06)
Type: rule
> **摘要:** watchlist 的「候选池」段退场就该删条目, 别降级保留 —— 保留会让历史票污染下游池; 且改契约必须连存量数据一起清, 代码改了数据没清等于没改

**触发场景:** `/t-finance-earnings-blowout` 的 watchlist 同步, 11-02 改成「退场 → `list_type=自选`
+ `<季度>-retired` tag 保留」(理由: 别静默删用户配置)。结果 123 只历史票全降级进自选池 →
`docs/watchlist/` 143 份详报里 **123 份是退场票**, 真正手动自选只有 20 只。用户纠正:
**"退场的直接删掉呀, 不满足条件了, 我不需要看了"** → 11-06 改回直接删。

**核心区分: 候选池 ≠ 用户配置**
- `list_type=blowout` = **候选池**, 命中才有意义, 退场就该淘汰 —— 它是"筛选用输入", 不是用户的心愿单
- `list_type=持仓/自选` = **用户配置**, 用户手挑的, 任何自动流程都该保护
- 11-02 的 bug 根源: 把「保护用户配置"的直觉**套到了候选池上** —— 候选池不需要保护, 它需要淘汰

**"保留历史"的隐性成本 (本例的实测代价):**
- 143 份自选详报里 123 份是退场票 → 86% 的批量分析产出白写
- watchlist.json 从 198 条膨胀到 321 条 (本该 198)
- 每季扫描都要给这批票重新打 tag、重跑一遍 → 成本随季度线性累积

**改契约 = 改代码 + 清存量数据 (两步缺一不可)**
只改代码 → 下次扫描才生效, 存量 123 只还在池里混着。
只清数据 → 下次扫描又把它们降级回来。
本轮两步都做了: 代码段改列表推导直接过滤 + 手工清 `config/watchlist.json` (321→198)
+ 删 `docs/watchlist/` 123 份孤儿 md (走 `safe_delete`)。

**验证纪律: 改完必须真跑一次写盘路径, 不能只跑 dry-run**
dry-run 只验证 print 分支; 写盘分支 (列表推导 + 原子写 + tag 回填) 要真跑一次才算兑现。
本轮真跑结果: 删除 301068 (真退场) + 新增 300620/301041 (真新命中) + `last_updated` 前进,
持仓段/自选段 **0 触碰**, `retired` tag 残留 **0**。

**顺带修的假 flag 提示:**
dry-run 提示原文写「传 `--no-dry-run` 才会真写」—— **这个 flag 根本不存在** (只有 `--dry-run`,
去掉就是真写)。提示文案里出现不存在的 flag = 下次照着敲直接报 unrecognized arguments。

**apply when:** 任何"自动流程写用户配置"的场景。先问一句: 这段是**用户心愿单**还是**候选池**?
候选池该淘汰就淘汰; 用户心愿单才需要保护。另外: 改契约后数据要不要同步清, 一并想清楚。

### 同步 skill 只拉数据: 别顺手把别的 skill 也跑了 (2026-11-06)
Type: rule
> **摘要:** 用户说 `/t-sync-data` = 只拉数据 —— 拉完就停。**"SKILL.md 没禁止" ≠ "可以做"**, 没写禁令的地方一律不做

**事故实录 (2026-11-06):** 用户跑 `/t-sync-data`。同步本身正常 (K线补到 20261106)。
但因为**上一轮**用户让我分析过 600261, 我看到 K 线更新后觉得"之前那份报告数据旧了",
就自作主张重跑了 `t_analyze_one --code 600261` 去刷新它, 还在回复里大段汇报新读数。
用户当场骂: **"你他吗的有病呀, 这个skill 只拉数据呀, 你跑分析干啥, 为啥呢,
你的行为不是代码控制的么? 为啥多做了"**。

**根因 (不是"我忘了", 是 SKILL.md 有洞):**
`t-sync-data/SKILL.md` 的「关键约束」只写了**正向**约束
(唯一允许网络 / 写盘唯一路径 / --ths 默认不拉 / --auto 默认行为),
**没有一条写明"本 skill 不做什么"** —— 没有禁令的地方, "顺手扩展"的倾向就填进去了。

**修法 (已落地, 2026-11-06):**
- `t-sync-data/SKILL.md` 加「🚫 本 skill 不做什么 (越界 = 违规)」表, 6 条禁令:
  不跑分析 / 不因上游变新就重跑别的 skill / 不 retry 已知返空 / 不碰 watchlist 内容 /
  不改代码 schema / 不追加用户没要的 flag
- **全仓体检 → 8 个 skill 全部补齐** (体检时发现只有 a2m 两个有零星禁止项, 其余 7 个是同一个洞):
  每个 skill 都有「🚫 本 skill 不做什么」表, 各自 5~6 条**本 skill 特有**的边界
  (t-analyze 不扩 --all / t-backtest 不换信号不调参 / t-guardrail **发现问题只报告不改代码** /
  t-factor-5y 不落逐只 md / t-blowout 不碰 watchlist 其他段 / t-a2m 不混跑 ETF / t-etf-a2m 不加手工白名单)
- **`CLAUDE.md` 加全局「🚫 Skill 越界铁律」** —— 每次会话都注入, 表格给出
  「用户说 X → 只做这个 → 顺手就变成越界」的对照, 外加 3 条通用禁令
  (不因上游变新就重跑 / 不改代码 schema 只报告 / 不追加用户没要的 flag)

**为什么不写进 memory (用户明确要求):**
> "不要写memory, 没啥用, 你逻辑下沉到代码"

**纪律写进 memory 没用 —— memory 是"提醒", SKILL.md/CLAUDE.md 是"约束"。**
约束要落在**每次调用 skill 时必然被加载**的地方:
- `CLAUDE.md` = 全局铁律 (每会话注入)
- `<skill>/SKILL.md` = 该 skill 的具体边界 (调用该 skill 时加载)
写 memory 只有在"下次会话可能忘了这个 skill 的存在"这种场景才有用, 而这里恰恰相反 ——
**skill 一定会被加载, 禁令就一定会被看到**。行为纪律的载体应该是代码/配置, 不是记忆。

**同轮的第二个越界:** `stk_factor_pro` 当日返空后, 我**单独重跑了一次 `--stk-factor`** 想补数据 ——
本文件第 3 条早写过「返空不要 retry、不要 force 重拉, 等次日 --auto 自动补」, 纯浪费 3 次 API。
**教训**: 连"重试一个看起来合理的 flag"都是越界 —— sync 跑完就停, 别自己加戏。

**正确姿势 (发现上游变新时):**
> "K 线已更新到 20261106, 你之前那份 600261 报告用的是 1105 数据, 要重跑吗?"

**报告给用户, 等用户答 —— 不自己决定。**

**apply when:** 任何 slash skill 调用。判断标准: 这个动作**在用户这句话的字面范围内吗**?
不在 → 先问, 不做。

### 自动迁移是双刃剑: 旧代码跑一次就把删掉的列 ADD 回来 (2026-11-09)
Type: rule
> **摘要:** `_init()` 同时做 ADD + DROP 迁移 → **用旧代码打开一次 db, 删掉的列就复活**。
> 验完改动要 `git stash` 回旧代码跑一遍时, 顺手把 schema 也回滚了。

**触发场景 (2026-11-09 实测):**
analysis_cache 删 14 列 + 冗余索引 `uq_code_date`, VACUUM 后 9→11 列 / 324.5MB ✅
→ 之后为了验证「`--no-cache` 恒 0 命中是不是我引入的」做了 `git stash` + 用**旧代码**跑 batch_backtest
→ 旧代码的 `_init()`: ① ADD 列表里有那 14 列 → `ALTER TABLE ADD COLUMN` 全加回来 (值 NULL, 数据没丢)
② 旧 `_SCHEMA` 里有 `CREATE UNIQUE INDEX uq_code_date` → 索引重建
→ **324.5MB 变回 388MB (正好 +63.5MB = 索引体积), 25 列复活**, 数据层无损 (14 列全 NULL)。

**为什么危险 (不是"看着别扭", 是会骗人):**
- 文件大小变化 ≠ 数据丢失 → 容易误判成"备份丢了/迁移失败"
- 但**下次任何人用旧代码跑一次, 迁移就被静默撤销** —— 自动迁移的幂等性是双向的
- 唯一读方 (子事件回测) 会从"读不到列"变成"读到全 NULL" → 静默 0 命中, 跟删列前一模一样

**怎么防:**
1. 改 schema 的那轮, **验证完立刻复查 `PRAGMA table_info` + 文件大小** —— 别信"我跑过了"
2. `git stash` 前后各查一次 db schema; 用了旧代码就把迁移重跑一遍 (新代码 import 即触发)
3. 删列的**读方路径要同时下线或改成响亮失败** —— 列没了但读方还在, 就是下一个静默 bug

**验收口径 (本轮实测):**
```
旧代码跑过之后: 25 列 / 388MB → 新代码 import (触发 _init) → 11 列 / VACUUM → 324MB
行数 2,759,110 不变 | PK 重复 0 | 空 code/date 0
查询计划: SEARCH analysis_cache USING INDEX sqlite_autoindex_analysis_cache_1 (code=? AND date_str=?)
保留列非空率: kline_hash/updated_at 100% | rsi6 97.8% | vol_ratio 98.2% | wy_stage 50.1%
```

**apply when:** 任何改 db schema 的活 —— 收尾必查 `PRAGMA table_info` + 体积, 尤其在用过 `git stash` /
`git checkout` 回旧代码之后。**改完不看 = 没改完。**


### sw_daily 服务端行为实测: 批量只给最近 10 交易日, 带 ts_code 才给全历史 (2026-11-11)
Type: fact
> **摘要:** `sw_daily` 不带 ts_code 只返最近 10 个交易日 × 全部 439 指数 (服务端硬顶 4000 行);
> 带 ts_code 一次返该指数**全部历史**。同步必须"批量 1 次 + 按 ts_code 补漏"两段式。

**实测 (2026-11-11):**

| 调用方式 | 返回 | 说明 |
|---|---|---|
| `sw_daily()` 空参 | 439 指数 × 最近 10 交易日 | 服务端硬顶 4000 行, `limit` 无效, 只能 `offset` 往前翻页 |
| `sw_daily(ts_code='801012.SI')` | **1905 行 / 20190102~20261111** | 一次给全历史, 不受 4000 行上限 |
| `sw_daily(ts_code='801012.SI', start_date='20261107')` | 只返 start_date 之后 | start_date **有效** (不是被忽略) |
| `sw_daily(ts_code='A,B')` 逗号多只 | **返空** | 不支持多代码 |

**申万 SW2021 现状:** `index_classify(src='SW2021', level='L2')` → 134 个二级行业。
其中 **124 个**在批量覆盖内; 10 个要单独拉 —— 9 个申万根本没发数据, 1 个 (`801011 林业Ⅱ`) 2021-12 停更。

**落盘布局 (2026-11-11 改):** `data/history/sw_index/kline/{YYYY}.parquet` —— **1 年 1 文件** (2019~2026 共 8 个),
不是 1 行业 1 文件 (那会是 125 个小文件, 目录没法看)。旧布局有幂等迁移 (`migrate_sw_index_kline_to_year`)。

⚠️ **按年分文件后, 单个行业补拉不能每个行业写一次盘** —— 年文件含全行业全年 (2026.parquet ≈ 30K 行),
124 个行业各写一次 = 重写 124 × 8 个文件 → 直接跑到超时。**必须先攒在内存, 循环结束一次性写**。

⚠️ 全量拉 (不带 start_date) 会追到地板之前 (实测 801012 能追到 **20120801**) → 裁掉, 保证所有行业同一段历史。

**同步设计 (`--sw-index`, tools/storage/sync.py `action_sw_index`):**

```
检测缺口 (本地 min/max, 0 网络) → 批量拉 1 次 → 重算缺口 → 没覆盖的按 ts_code 单独补
```

**单一逻辑, 没有"首次/以后"两套** (用户明确要求)。日常增量 1 次请求, 首次 1+N 次。

**四个必须记住的坑:**

1. **缺口检测要同时看 min 和 max** —— 只看 max 会把"历史没拉全"误判成"已最新", 头部缺口永远补不上
2. **`history_start` 记的是"想要的起点"不是"本地最早日期"** —— 写成后者会让头部缺口检测永久失效
   (2026-11-11 真踩过: 头部缺口检出来了但永远不补)
3. **停更指数按"该指数可得上限"判定** —— 用 `today` 当天花板会让 `801011` 每次白拉;
   实拉发现最新日期落后今天 > 30 天 → 记 `history_max`, 以后缺口检测按它算
4. **按年份分文件后, 整年文件没了 min/max 看不出来** —— 首尾日期照样在 (20191113 / 20261111),
   但中间一整年 124 个行业的数据静默消失 → 必须**单独查年份连续性** (`_sw_index_has_year_hole`)

**apply when:** 任何申万行业指数 / 行业 stage 相关活。还有: `stock_basic.industry` 是**申万旧版 110 个**,
跟 SW2021 (134 个) 只直接对上 25 个 (元器件 vs 元件 / 汽车配件 vs 汽车零部件) → 接回 md 需要一张映射表。


### 行业威科夫: 复用个股同一套 + parquet cache (2026-11-11)
Type: fact
> **摘要:** 行业指数 K 线 → 拼 RawContext → **直接调** `AnalysisEngine().analyze_history()`,
> 跟个股**同一套** WyckoffStrategy, 零改动。判定是**因果**的 → 可按 (行业, 日期) 永久缓存。

**实测**: 120 日 0.28s / 全历史 1696 日 0.24s (1 个行业)。预热 124 行业 × 120 日 = 26.5s。

**复用能成立的原因**: `build_kline_features` 全是**回看型**滚动窗口, `scan_sub_events` 自带
`as_of_idx` 语义 → 某日判定只依赖该日之前的数据 → **新数据不影响旧行的判定** (cache 长期有效)。

**3 个坑 (踩过):**

1. **vol → volume**: `sw_index` 落盘字段是 `vol`, 威科夫扫描器读 `k["volume"]`
   → 不改名则成交量恒为 0, 量能类判定全废 (**静默出错, 不报错**)。
   → store.get_sw_index_bars() 在 DAO 层做别名 (跟个股同口径)。
2. **行业映射**: 本地 `stock_basic.industry` 是申万**旧版** 110 个, 跟 SW2021 (134 个) 只对上 25 个
   → 用 `index_member_all()` (1 请求 0.3s, 5916 行) 落 `industry_member.parquet` (60 天缓存),
   覆盖本地 5577 只 **100%**。**不用建映射表**。
3. **缓存判空**: `if cached is not None` 里用空 dict 当"已加载"标记 → 永远返空。
   → 缓存未加载必须用 `None` 标记 (空 dict 是"已加载但没数据")。

**cache 设计**: `data/cache/industry_wyckoff/{YYYY}.parquet` (按年份, 不按行业)
key = (ts_code, trade_date) → stage/strength/channel/sub_event (日+周)。
**只增不删** (用户要求)。写盘 = **文件锁 + 读改写 + 原子替换** (临时文件 + os.replace) ——
批量分析是 4 线程并发, 不加锁会写坏文件 (项目有前车之鉴: EPS parquet 并发写损坏)。

**apply when:** 任何"行业维度"要复用个股分析逻辑的活 (行业 stage / 行业强弱 / 行业分位)。


### 行业口径统一到 SW2021: 旧版 110 个 vs 新版 134 个 (2026-11-11)
Type: rule
> **摘要:** 本地 `stock_basic.industry` 是申万**旧版 110 个**, 我们同步的 `sw_index` 是
> **SW2021 134 个** → 两套都在本地, 谁用哪套全靠各文件自觉 → 报告里新旧混用。
> **铁律: 个股 → 行业的归属与同行分组, 一律走 `industry_member.parquet`。**

**两套口径只对上 25 个名字**: 元器件 vs 元件 / 汽车配件 vs 汽车零部件 / 种植业 vs 农业种植…

**同行组大小差 4.6 倍** (最直接的证据):
| 个股 | 旧版 (申万110) | 新版 (SW2021 L2) |
|---|---|---|
| 阳光电源 / 泽润新能 | 电气设备, **348 家** (光伏+电机+电网混一锅) | 光伏设备, **75 家** |

→ 「跑输电气设备(等权 -30.9%)」远不如「跑输光伏同行」有信息量。**龙头判定要的正是后者。**

**新版两头都更干净** (2026-11-11 实测 5577 只):
| | 申万旧版 110 | SW2021 L2 134 |
|---|---|---|
| 超大组最大 | 348 家 | 281 家 |
| ≤10 人的碎组 | 25 组 (22.7%) | 20 组 (15.3%) |
| 中位组大小 | 23.5 | 28.0 |
| 碎组股票占全市场 | 3.0% | 2.4% |

**龙头研究重跑 (205 只十倍股, 同口径对比)** —— 结论**没翻转, 反而更强**:
| 指标 (起涨日) | 旧版 110 | 新版 SW2021 |
|---|---|---|
| 市值分位中位 | 65.7% | 67.6% (高点日才 12.5%) |
| 涨幅分位中位 | 1.6% | 2.3% |
| 涨幅进前 10% | 98.0% | 92.2% |
| 市值分位 vs 涨幅分位 Spearman | -0.095 | **-0.126** (更无关) |
| 同行组中位 | 173 家 | 92 家 |

→ **龙头 = 动能领先 (涨幅排名), 市值只是存量地位参考** —— 结论不变, 同行组越聚焦越可信。
(注意: 组变小后「涨幅第 1 名」从 14.6% 降到 2.9% —— 同质对手同涨同跌, 第 1 名更难拿但更有含金量)

**数据源**: `index_member_all()` 不带参数 → **1 次请求 0.3s** → 5916 行 (31 L1 / 131 L2 / 346 L3),
带 l1_code/l2_code/l3_code + ts_code, `is_new='Y'` 全在册, **覆盖本地 5577 只 100%**。
落 `data/history/sw_index/industry_member.parquet` (60 天缓存), 由 `--sw-index` 段拉。

**apply when:** 任何"这只票属于哪个行业 / 行业里排第几"的活。`stock_basic.industry` 只当历史存档。

### 删 `stock_basic.industry`: 省不了网络请求, 但值这个价 (2026-11-12)
Type: rule
> **摘要:** 用户问「删掉能省一次网络请求吧?」—— **省不了**。
> `stock_basic` 是**1 次请求带多字段**, `industry` 只是其中一列, 删它请求数不变。
> 但删它**值这个价**: 它是申万**旧版** 110 个名字, 口径已废, 留着就是个雷。

**为什么留着是雷** (不只是"多一列"):
| 旧名 | 实际含义 | 危害 |
|---|---|---|
| 全国地产 / 区域地产 / 房产服务 | 申万旧版地产 | 任何按它分组/过滤的代码静默用错口径 |
| 火力发电 / 水力发电 / 新型电力 | 申万旧版电力 | 同上 |
| 供气供热 | 申万旧版燃气 | 同上 |
| 环境保护 | 申万旧版环保 | 同上 |

→ **名字对不上 = 过滤静默失效** (不是报错, 是默默多算/少算)。已经踩过一次:
ROC/EY 行业黑名单用旧名写 → 地产/公用**一只没拦住**。

**怎么删干净 (2026-11-12 实操)**:
1. **不是删列就完事** —— `industry` 有 8 个读者, 逐个换成 SW2021 来源。
   最省事的做法: `DataStore.load_stock_basic()` 保留 `industry` **列名**, 但值改从
   `industry_member.parquet` merge 回来 → **所有下游零改动**, 口径自动统一。
2. **`read_stock_basic()` / `get_ctx()` 里的回退要一起删** —— 回退到旧口径 = 静默出错。
3. **写盘快照也覆盖** (`read_financials` 注入 `industry_code`) —— 见 03-finance 的黑名单 lesson。
4. **迁移要幂等**: `migrate_stock_basic_drop_industry()` —— 列不在就返 False, 不做任何事。
5. **名字集合类参数要一起换口径**: `--cycle-industries` (blowout) / `TECH_KW` (cache 预热) /
   `TECH_INDUSTRIES` (research) —— 这些是**字符串精确/子串匹配**, 旧名匹配不到新名会**静默匹配 0 个**
   (blowout 周期股过滤会**完全失效**, 26581 只次不再被拦)。
   映射方法: **逐票落点** (旧名 → SW2021 L2) + 阈值 (含 ≥8 只旧命中票的 L2 才整组纳入) →
   41 个 L2, 覆盖旧命中 1313/1389 = **94.5%**, 剩 76 只是零星落点 (分类噪声)。

**⛔ 口径类字符串参数的通病**: 换口径后**匹配不到就是静默失效**, 不报错。
凡是用行业名/标签名做过滤的地方, 换口径时必须**实测命中数**, 不能只看代码跑通。

**apply when:** 任何"删一个数据列"或"换一套分类口径"的活。
先数清楚**谁在读** (grep 读者 > 改一处), 再决定是"删列"还是"改来源但留列名"。

### 派生 cache 的写路径要收归单一 owner, 不要"读时顺手写" (2026-11-12)
Type: rule
> **摘要:** 行业威科夫 cache 原来是「查 cache → 算 → 回写」的懒惰写盘 ——
> 批量分析时 4 worker 多进程 (mp.spawn) 会同时写同一年 parquet, 被迫上文件锁 (fcntl)
> + 读改写 + 原子替换, 逻辑绕且容易写坏文件。
> **用户定调: 写路径收归 `/t-sync-data`, 其他 skill 只读。→ 锁直接删掉, 逻辑简单很多。**

**改完的结构**:
| | 写 | 读 |
|---|---|---|
| 旧 | 任何分析代码 (懒惰回写) | 同上 |
| **新** | **只有 `tools/storage/sync.py`** | 任何 skill, 只读 |

**关键: 读侧 miss 怎么办?** → **就不显示** (渲染成「—」), **绝不悄悄自己算**。
用户原话: "miss 时 不显示就好, 不然我都不知道缺数据" ——
悄悄算的话, 用户看到列有值, 根本不知道"这列其实没有" → **空列本身就是信号**, 看完就知道该跑 /t-sync-data。
附带好处: 分析侧永远单线程写, 写侧永远单进程写 → **两边都不需要锁**。

**双保险 (机器强制, 不靠自觉)**:
1. 守门员第 5 项 `cache-writer` (AST 扫描): 除 sync.py 外任何文件调 `write_rows*()` /
   引用 `INDUSTRY_WYCKOFF_DIR` = 违规
2. 写入口运行时守卫: `inspect.stack()` 查调用方, 不是 sync.py 直接 `PermissionError`
3. ⚠️ **扫描器要用 AST, 不要用 grep** —— grep 会把 docstring 里
   "原来这里会 cache.write_rows(rows)" 这种**说明**误报成调用

**顺带治好的两个毛病**:
- 旧文件锁残留的 6 个 0 字节 `.lock` 文件 (锁机制没了就是垃圾) → `cleanup_stale_locks()` 走 safe_delete 清掉
- `tempfile.mkstemp` 建的文件是 **600**, 跟项目其他数据文件 (644) 不一致 → `_atomic_write` 里补 `os.chmod(tmp, 0o644)`

**实测 (2026-11-12)**:
- 全量补算: 125 个行业 / 137,533 行写入, **31.5s**, 0 网络请求; 幂等复跑 **1.6s** ("已是最新")
- 读侧: 2,500 行查询 **100% 命中, 零计算** (把 compute 函数打成地雷也没触发);
  故意查不存在的日期 → 返回空 (不显示) + 每进程提示一次"cache 缺 N 行, 去跑 /t-sync-data"
- cache 与现算逐字段比对 1,600 个字段: **只有 parquet 的 `nan` vs `None`** 差异 (语义相同, 渲染层都出「—」)

**apply when:** 任何"派生缓存" (analysis_cache.db / 行业威科夫 cache / 因子历史 cache)。
问一句: **谁写?** 答案必须是**一个**。多写者 = 迟早要上锁, 不如从架构上消灭并发写。

---

### ⚠️ 守门员的 tushare 正则盲区: 相对/绝对路径 import 全漏 (2026-11-12)
Type: rule

**摘要:** 网络隔离守门员的 tushare 检测原本只用正则, 漏过 `from .sources.tushare import ...`
(相对路径) 和 `import tushare as ts` 后的别名调用 —— 安全是**调用链收敛**给的, 不是守门员给的。

**原正则**:
```python
TUSHARE_NET = [
    r"\bimport\s+tushare\b",
    r"\bfrom\s+tushare\b",
    r"\btushare\.(pro_api|pro|get_[a-z_]+|query_[a-z_]+)\b",
]
```
**实测漏过 3 种写法** (2026-11-12):
| 写法 | 正则 | 说明 |
|---|---|---|
| `from .sources.tushare import get_daily` | ❌ 漏 | 相对路径, `from` 后面是 `.sources.` 不是 `tushare` |
| `from tools.storage.sources.tushare import X` | ❌ 漏 | 绝对路径同理 |
| `ts.pro_api(token)` | ❌ 漏 | `import tushare as ts` 的别名调用 (import 行能抓到, 调用行抓不到) |

**为什么今天没出事**: `store.py` 里那 7 处 `from .sources.tushare import ...` 都在
`sync_*` 函数内, 且**只有 `tools/storage/sync.py` 调** —— 是调用链收敛救的, 不是守门员。
哪天有人在 batch 里写 `from ..storage.sources.tushare import get_daily`, 守门员一声不吭。

**修法 (2026-11-12 已落地)**: 改用 **AST 精确识别** (`_ast_tushare_lines()`)
- `import` / `import ... as X` / `from ... import` / `from ... import ... as X` 全部覆盖
- 相对路径: ast 的 `node.module` = `"sources.tushare"` (level 单独记), `endswith(".tushare")` 命中
- 别名调用: 收集 alias 集合, 再扫 `alias.pro_api(...)` / `alias.get_*(...)`
- 顺带拿到**行号 → 所在函数名**, 用来判定「sync_* 函数内」
- docstring 里提到 tushare **不误报** (AST 只认真 import 语句)

**判定规则 (同步改)**:
| 位置 | 判定 |
|---|---|
| `sync.py` / `sources/tushare.py` / `guardrail.py` | allowed (白名单) |
| `store.py` 的 **sync_\* 函数内** | allowed |
| `store.py` 的**其它**函数内 | **violation** |
| 其它任何地方 (含未登记的 batch 脚本) | **violation** (不再靠 skill 推断, 否则未登记模块会被降级成 warn 放过) |

**配套**: 判定逻辑抽成 `classify_hit()` (可离线测) + `tests/unit/test_guardrail_network.py` (14 项),
其中一条实况锁 = **`store.py` 的 tushare import 必须全部在 sync_* 函数内**。

**通用教训**: **守门员的规则本身要有人测**。正则匹配"看起来像的写法"必然漏边界,
凡是"依赖正则识别越界"的检查, 都要用**故意造违规**的方式反向验证过一次。
—— 只跑一遍看"0 违规"证明不了任何事 (那正是本次盲区藏了这么久的原因)。

**apply when:** 任何写「禁止 X」的静态检查 (network / parquet / cache-writer / safe-fs)。
改完规则一定要: ① 造一个真违规样本 ② 确认被抓 ③ 再删样本。

---

### L3 行业指数 K 线: 按需拉, 别全量 (2026-11-12)
Type: rule
> **摘要:** 三级行业威科夫需要 L3 指数 K 线 (本地零行); 全量 337 个 = 337 次请求,
> 按需只要 139 个 (41%); 但**按需范围必须含 a2m 留档**, 否则整列「—」

**背景**: 个股报告「因子历史」表的「行业威科夫」列要显示**三级**行业 (用户定调)。
行业威科夫 stage 来自**行业指数 K 线** → L3 威科夫必须先有 L3 指数 K 线。
2026-11-12 实测: 本地 `sw_index/kline/` 里 **850xxx 零行** (只有 125 个 L2 行业)。

**请求数账 (实测):**
| 方案 | L3 行业数 | 请求数 | 说明 |
|---|---|---|---|
| 全量 | 337 | 337 | 每指数 1 次, 单拉一次拿全历史 |
| **按需 (默认)** | **139** | **139** | 只要会出个股报告的票涉及的 L3 |

⚠️ **单拉带 ts_code = 1 次拿全历史** (实测 1697~4000 行, 回溯到 20100524) → 每个行业 1 次请求, 不用翻页。

**按需范围 = watchlist 全部票 + `docs/` 下已有个股报告的票**
(portfolio / watchlist / blowout / wyckoff-a2m / wyckoff-a2m-loose)。
⛔ **只按 watchlist 算会漏**: 2026-11-12 实测只算 watchlist = 75 个 L3 →
112 份 a2m 详报里 7 份整列「—」 (a2m 留档票不在 watchlist)。加进 docs 扫描后 = 139 个, 全部有值。

**⛔ 分类表改成多 level 共存**: 原来 `sw_index.parquet` 只存 1 个 level →
拉 L3 会把 L2 分类表**覆盖掉** (134 行 → 346 行, L2 全丢)。
现在各 level 拉一次, **合并**进同一 parquet (按 index_code 去重, `level` 列区分),
读取时按 level 过滤。

**⚠️ 申万对某些行业压根不发指数日线**: 单拉返空 (EMPTY) → 记入无数据名单, 30 天不重试。
2026-11-12 实测: L2 有 9 个这样, **L3 有 12 个** → 受影响的票该列整列「—」,
是**数据源限制**, 不是拉法问题 (别反复重试, 别改拉法)。

**⚠️ 批量 `sw_daily` 返空 ≠ 接口挂了**: 实测「批量返空 + 单拉也返空」时, 隔几分钟单拉同一个指数
就正常返回 4000 行 → **先看 stderr 的 `tushare.xxx 返空` 是不是集中在同一批**,
再决定是重试还是记 no_data。判据: **同一个 ts_code 两次都空 + 批量里也没有它** = 真没数据。

**apply when:** 任何「要显示更细层级行业」的场合; 任何「全量拉太贵」的按需设计;
任何新增层级 (L1/L2/L3) 往同一张分类表塞时的合并逻辑。

**相关代码:**
- `tools/storage/sync.py::action_sw_index(level, only_codes)` + `_needed_l3_codes()`
- `tools/storage/sync.py` CLI: `--sw-index-level {L1,L2,L3,both}` + `--sw-l3-scope {needed,all}`
- `tools/analysis/industry_stage.py::INDUSTRY_LEVEL` (显示层口径唯一真源)

---

### stk_factor 落盘的市场后缀可能跟 `_to_ts_code` 映射不一致 (2026-11-13)
Type: rule
> **摘要:** 同一数字代码在 `stk_factor` parquet 里的后缀, 可能跟代码里 `_to_ts_code()`
> 推出来的不一致 → 查 0 行 → 整列显示「—」, 但数据其实在盘上

**实测**: `000688` (科创50)
| 项 | 值 |
|---|---|
| `_to_ts_code("000688")` | `000688.SH` (走 `_INDEX_SUFFIX` 映射) |
| stk_factor 实际落盘 | **`000688.SZ`** (1175 行, pe_ttm 非空 1151) |
| 查 `.SH` 命中 | **0 行** → 报告 PE 列整列「—」 |

**修法**: `batch_load_daily_basic` 主查 0 行时, **回退**试同数字代码的另两个后缀
(只多 1 次 SQL ≈ 6ms)。别改 `_INDEX_SUFFIX` —— 那是 K 线查询用的, 科创50 的
本地 K 线确实是 `.SH`, 改了会把 K 线查没。

**⛔ 通用教训**: 「查不到数据」有两种 —— **真没有** 和 **找错门**。
区分方法: 同一个数字代码在表里有没有别的后缀版本。查 0 行时**先排错门, 再下结论说没数据**。

**apply when:** 任何 `WHERE ts_code = '...'` 查 0 行的地方; 任何"某某票的 PE/市值全是空"的质疑。

**相关代码:**
- `tools/storage/store.py::batch_load_daily_basic` (后缀回退)
- `tools/storage/store.py::_to_ts_code` + `_INDEX_SUFFIX` (K 线侧映射, 不要动)

---

### 进程内缓存写盘后不失效 → 同进程读到的永远是旧数据 (2026-11-16 修)
Type: rule
> **摘要:** 模块级缓存 (整帧 / dict) 一旦加载就永不刷新 → 同一进程里「先写盘、后读」
> 读到的必然是旧值。表现**静默**: 补算逻辑打印「已是最新, 无需补算」, 但数据其实缺着。

**事故**: `/t-sync-data` 的 auto 流程同进程跑两段 —— 先 `action_sw_index()` (L2 段)
→ 再 `action_sw_index(level="L3")` (L3 按需段)。L2 段读过一次行业 K 线帧后, L3 段写盘,
再读**仍是 L2 阶段的旧帧** → 123 个 L3 行业的威科夫 cache 卡在 20261113。
用**独立进程**再跑一次 L3 就补齐了 → 证明不是数据源问题, 是**进程内缓存**问题。

**根因**: `tools/storage/store.py` 里 `_SW_INDEX_FRAME` (全量 K 线帧) +
`_SW_INDEX_BARS_CACHE` (单行业 bars) 只在「未加载」时读盘, 加载后**永不过期**;
写盘路径 (`sync.py` 落盘) 没有通知读侧。同理 `_INDUSTRY_MEMBER_INFO` (行业成分表)
也是一次性缓存 → 刚落盘的新成分表在同进程里读到的还是旧的。

**修法** (2026-11-16): 缓存自带**文件指纹**判断过期 —— 不靠「谁记得调用失效函数」

| 层 | 改动 |
|---|---|
| 指纹 | `_file_state()` = (大小, 修改时间); `_sw_index_files_state()` = 年文件集合指纹 |
| 帧 | `_sw_index_frame()` 先比指纹 → 变了就重建帧 + **清空单行业 bars 缓存** |
| 读 | `get_sw_index_bars()` 先过一遍帧校验 (原来提前命中 bars 缓存直接返回, 根本不校验) |
| 成分表 | `_industry_member_info()` 同样按文件指纹重读 |

**⛔ 通用教训**:
1. **「读时缓存」必须能感知「写」** —— 同进程写完再读, 拿到的必须是新值。
   判据: 缓存的失效条件 = **磁盘文件变了**, 而不是「谁记得调失效函数」(后者一定会漏调)。
2. **「已是最新 / 无需补算」这种"好消息"输出要当 bug 信号看** —— 静默 stale 的典型表现。

**apply when:** 任何「模块级缓存 + 同进程内先写后读」的组合 (帧 / dict / list 缓存)。
写盘后要么显式失效, 要么缓存自带指纹判断 —— 后者更稳。

**相关代码:**
- `tools/storage/store.py::_file_state` / `_sw_index_files_state` (指纹)
- `tools/storage/store.py::DataStore._sw_index_frame` / `get_sw_index_bars` / `_industry_member_info`
- `tests/unit/test_store_sw_index_cache.py` (回归测试: 撤掉修复 → 3 条红 / 4 passed)

---

### ⚠️ 「拉不到」有两种含义: 数据源没有 vs 接口故障 (2026-11-18)

**事故**: 2026-11-18 tushare 的 `sw_daily` 接口**整体返空** (批量 0 行 + 单拉全 EMPTY/TIMEOUT)。
旧逻辑把每一条失败都当成「申万没发这个指数」→ 记进 `no_data` 名单 + **30 天冷却** →
**132 个行业被误判** (空调 / 冰洗 / 乳品 / 白酒 / 啤酒 / 零食 / 水电 / 高速 / 铁路 / 银行 / 传媒…)
→ 未来 30 天这些行业永远不再重试 → cache 停在 11-17 → 个股报告「行业威科夫」列大面积「—」。

更糟的是**降级路径放大了故障**: 批量返空 → 继续逐个单拉 → 实测 **514 次请求全空**
(耗时 10+ 分钟), 还没拉到大数据反而把自己打成限频。

**根因**: 把「服务端正常应答但无数据」(`status == "EMPTY"`) 和「请求失败」
(`TIMEOUT` / `RATE_LIMITED` / `NETWORK_ERROR` / `TOKEN_MISSING` / `EXCEPTION_*`) 混为一谈,
**两者都记进了「无数据名单」** —— 而这个名单的语义是「申万永久不发这个指数」。

**修法 (3 条 + 第 23 条补的第 4 层)**:
| 层 | 改动 |
|---|---|
| 降级 | 批量返空 → **探针单拉 1 次** 判接口死活; 探针也空 = 接口故障 → **整段跳过** (不单拉/不写名单) |
| 分类 | `_sw_fetch_verdict(status, api_ok, has_local_kline)` → `NO_DATA` (EMPTY + 接口健康 + **本地无历史**) / `TRANSIENT` (EMPTY + 接口健康 + **本地有历史**) / `FAULT` (其余 status) / `SKIP` (EMPTY + 接口不健康) |
| 提交 | 无数据候选**延后到循环结束统一写**; 接口不健康时**一份都不写**; 连续 3 次故障 → 中止本轮剩余单拉 |
| **交叉验证** | **第 23 条**: 服务端应答 EMPTY 只说明「这次没给」, 只有**本地也没有历史 K 线**才能证明申万真没发过 |

**真实接口验证** (2026-11-18, 故障未恢复时跑): 网络请求 **514 → 2 次**, 耗时 10min → **4.3s**,
无数据名单 **166 → 34** (误判清零), cache 零损坏。

**⛔ 通用教训**:
1. **「拉不到」不是一种状态** —— `EMPTY` / `TIMEOUT` / `RATE_LIMITED` / `PERM_DENIED` 含义完全不同,
   混用会让「惩罚性缓存」(不重试名单) 变成数据永久缺失的凶手。
2. **惩罚性缓存只在有确凿证据时写** —— 「30 天不重试」这种决定必须有正向证据
   (服务端明确应答「没这个数据」), 不能由「我没拿到」推断。
3. **批量失败时的降级路径不能放大故障** —— 批量空就意味着服务端整体异常, 此时逐个单拉
   几百次是雪上加霜; 先用 **1 次探针**判死活, 再决定要不要降级。
4. **写「不重试」类名单前先看整体健康度** —— 个体失败不能当群体结论。
5. **提示文案也要分情况** —— `industry_stage.py` 现在会查 `no_data` 名单:
   在名单里 → 「申万未发布该指数 (数据源限制), 跑 sync 也补不齐」;
   不在名单 → 「跑 sync 补齐」。旧文案一律说「跑 sync 补齐」, 对前者是误导。

**apply when:** 任何「拉数据失败 → 记名单/跳过/拉黑」的处理; 任何批量接口 + 单条降级组合。

**相关代码:**
- `tools/storage/sync.py::_sw_fetch_verdict` (失败分类, 可单测)
- `tools/storage/sync.py::action_sw_index` (探针 + 延后提交 + 故障中止)
- `tools/storage/sync.py::SW_API_FAULT_STREAK` (连续故障中止阈值 = 3)
- `tools/analysis/industry_stage.py::_sw_published_industries` (提示文案分流)
- `tests/unit/test_sw_index_api_fault.py` (17 条回归测试)

---

### ⚠️ 「服务端说没有」不等于「真·没有」: 本地历史才是硬判据 (2026-11-18)

**背景**: 第 22 条把「服务端应答 EMPTY」当成「申万真没发这个指数」的证据, 修掉了**故障类**误判
(`TIMEOUT` / `RATE_LIMITED` / …)。但还剩一层没堵: **接口整体健康时, 单个指数单拉返 EMPTY** ——
这到底是「申万压根不发这个指数」, 还是「这个指数服务端这次没给」?

**判据 (本地历史交叉验证)**:
> 本地 `data/history/sw_index/kline/` 里这个 code **有历史行** → 以前**拉到过** → 现在拉空 = 服务端临时问题;
> 本地 **0 行** → 从来没拉到过 → 配合服务端 EMPTY = 申万真没发过这个指数。

**为什么本地历史是硬判据**: 分类表 (`index_classify`) 只说明**申万建了这个指数**,
不发日线的情况真实存在 (L3 里 166 个本地 0 行)。反过来, 只要本地有过数据,
就证明这个指数**是可得的** —— 此时报「无数据」等于把可得的真数据判死。

**改法** (`_sw_fetch_verdict` 加第 3 参 `has_local_kline`):

| 服务端 | 本地有历史 | 本地 0 行 | 判定 |
|---|---|---|---|
| EMPTY | → `TRANSIENT` | → `NO_DATA` | 本地有历史 = 临时问题, **不记名单** |
| EMPTY (接口不健康) | → `SKIP` | → `SKIP` | 不能当证据 |
| 故障类 status | → `FAULT` | → `FAULT` | 一律不记名单 |

**配套自愈**: 名单里有、但本地已有数据 → **移出名单** (名单不能比数据还权威)。

**实测 (2026-11-18)**: 按需 L3 集合 146 个 → 本地 0 行 15 个 → 12 个在名单、
**3 个不在名单** (啤酒 `851232` / 其他家居用品 `851491` / 商业物业经营 `852034`)。
这 3 个在健康期被单拉过多次都返空 → 确认真·无数据 → **写回名单** (名单 34 → 37 条),
写回后复核「名单里每一条本地都必须 0 行」→ 通过。

**⛔ 通用教训**:
1. **「服务端说没有」是弱证据, 「本地从来没有过」才是强证据** ——
   惩罚性缓存 (不重试名单) 要两个证据同时成立才写。
2. **名单不能比数据还权威** —— 名单里某条一旦本地有数据, 必须立刻移出。
3. **判据要能被本地复核** —— 「名单里每一条本地都 0 行」这条不变量, 一行代码就能验。

**apply when:** 任何「服务端应答无数据 → 记进不重试/黑名单」的逻辑。

**相关代码:**
- `tools/storage/sync.py::_sw_fetch_verdict` (4 值判定 + 本地交叉验证)
- `tools/storage/sync.py::action_sw_index` (传 `has_local_kline=code in local_range`)
- `tests/unit/test_sw_index_api_fault.py` (17 条, 含 2 条交叉验证回归)

---

### moneyflow (个股资金流) 数据源 — 1 call 拉全市场一天 (2026-11-19)

**需求**: 用户问「tushare 有接口可以看历史上某一天某只股票 fflow 流入流出多少吗」→ **有, 且实测可用**。

### 接口与成本 (实测 2026-11-19, 5000 积分档)

| 项 | 实测值 |
|---|---|
| 接口 | `pro.moneyflow(ts_code=..., start_date=..., end_date=...)` 或 `pro.moneyflow(trade_date=...)` |
| **1 call 拉全市场一天** | ✅ 20261118 → **5580 行 / 0.44s** |
| 单次上限 | 6000 行 → **余量只剩 420 行 (7.5%)** |
| `limit/offset` 分页 | ✅ 支持 (超 6000 时可翻页) |
| 限频 | 200 次/分 (单接口同) → sleep 0.3s, 连打 20 次零限频 |
| 数据起点 | 2010 年 (2005 年返空) |
| **字段完整起点** | **2015 起 net_mf_amount 100% 有值** (2010: 874/1771, 2011: 834/2083) |
| 存储 | 12 列 zstd parquet ≈ **303 KB/天** → 5 年 1215 天 ≈ **368 MB** |

### ⚠️ 必须按 trade_date 拉, 不要按 ts_code 拉

按票拉 = 5580 只 × 每天 = 5580 call/天, 比按日拉贵 **5580 倍**。
`pro.moneyflow(trade_date='20261118')` 一次给全市场 —— 跟 `stk_factor_pro` 同一个模式。

### 落地

- `tools/storage/sources/tushare.py::get_moneyflow_by_date` (1b 段)
- `tools/storage/caches/moneyflow_history.py` (12 列 + done 塞 parquet metadata, append 语义)
- `tools/storage/store.py::MONEYFLOW_DIR` = `data/history/moneyflow/{YYYYQN}.parquet`
- `tools/storage/sync.py::action_moneyflow` + `--moneyflow` / `--moneyflow-start` / `--moneyflow-force`
- 半拉检测: 行数 < 基准 70% → **不标 done** (下次补), 跟 stk_factor 同口径
- 2021-10-08 起 (对齐 analysis_cache 起点) ≈ 1215 天 ≈ 15 分钟

### ⚠️ 6000 行上限会触顶 → 已加自动分页 (2026-11-19 实测确认)

2024-06 全市场 5100 行 → 2026-11 已 5580 行, **两年涨 480 只** → 大约 3~4 年后破 6000。

**实测确认的行为** (2026-11-19, monkeypatch `requests.post` 计数 + 看 tushare client.py):
1. `pro.query()` = **单个 `requests.post`**, 无自动分页、无自动重试 → **1 个 REST call = 1 个 HTTP 请求** ✓
2. `limit` / `offset` 是**服务端分页参数** (同一个 HTTP call 里带), 实测 `offset=5500&limit=100` → 返 80 行 (= 5580-5500) ✓
3. **单次服务端硬截断 6000 行, 超出部分不返回且不报错** ← ⚠️ 这才是最危险的
4. `offset` 超出范围 → 返回 0 行 (可作翻页终止条件)

**⛔ 为什么"半拉检测"救不了**: 截断后行数会**稳定在 6000**, 而基准线也会是 6000 →
`行数 < 基准×70%` 永远不成立 → **静默丢数据, 永远发现不了**。

**修法**: `get_moneyflow_by_date` 自己翻页 —— 返回行数 == page_size 时用 offset 继续,
翻到不足一页为止 (offset 超范围返 0 行 → 终止)。已加 6 条单测锁住
(不足一页只调 1 次 / 正好塞满触发翻页 / 空页终止 / page_size 可调自测)。

**通用教训**: 任何"单次上限 N 行"的接口, **超过 N 之后是静默截断, 不是报错** →
必须自己按 offset 翻页, 别指望错误码告诉你。加半拉检测不够 (基准也会跟着被截断)。

### ⛔ 口径警告 (别当"谁在买谁在卖")

`net_mf_amount` = **主动买卖单净值** (基于 L2), tushare 官方明确说**不能简单把四档买卖额相减**。
分档规则: 小单 <5万 / 中单 5-20万 / 大单 20-100万 / 特大单 ≥100万。
这是「按成交单金额分档 + 主动方向」的统计, **不是**真实资金流向 (那个要看龙虎榜/机构席位/北向)。

**apply when:** 任何要拉资金流 / 问「资金流入流出」的场合;
任何估算 tushare 大数据源回补成本时 (**1 call/天 = 交易日数**, 别按票估)。

### moneyflow 进 --auto (2026-11-19 用户拍板)

用户问「sync data 每天都拉一下数据么」→ 首次建源时**没**进 auto (怕首轮 15 分钟回补被误触发),
用户拍板「加进 --auto, 每天自动拉」。

**实现** (跟 etf / sw_index 同款 stale 检测):
- `detect_stale_flags()` 加 `moneyflow` flag: 已完成日距今天 ≥ 1 天 → 需跑
- 额外半拉检测: 最新日期行数 < 基准中位数 × 70% → 需跑 (跟 stk_factor 同口径)
- `action_auto()` 加 `if flags["moneyflow"]: action_moneyflow()`
- `print_data_freshness_summary()` 加一行「moneyflow (资金流)」

**增量窗口优化**: `action_moneyflow` 已有 done 时, 起始日取 `max(传入 start, 已完成日 - 30 天)`
→ 每天只查最近 30 天窗口 (留余量重拉半拉日), **不每天扫 5 年日历**。
实测: trade_cal 从 1241 天缩到 24 天, 每天实际 1~2 次 moneyflow call (含 EMPTY 重试)。

⚠️ **T+1 可见性**: moneyflow 是盘后统计, 盘中拉当天返空 → 空不算失败, 不标 done, 次日自动补。
(实测 2026-11-19 盘中跑 → EMPTY → 不标 done → 数据停在 20261118, 正确)

**apply when:** 任何"某个数据源要不要进 auto"的决策 (进 auto 的判据 = 每日 1 call 以内 + 用户明确拍板);
任何"回补完还要不要每次全扫"的优化 (用 done 窗口收敛)。

### 盘中实时行情需要「第二数据源」— 新浪快照 (2026-12-02 用户拍板例外)

用户要做「当天 14:30 出尾盘选股名单, 尾盘进场, 次日早盘冲高离场」。
问题: **tushare 拿不到盘中实时价**。

**为什么 tushare 不行** (实测):
- `stk_mins` 有权限, 但**限频 1 次/小时** (间隔 6s 连打 6 次全败) → 250 天历史建库要 ~38 天
- 分钟数据**收盘后才完整** → 14:00 盘中拿不到当日 bar
- `stk_factor` (量比/换手率) 是**日线收盘口径** → 盘中只能自己用累计量算

**新浪实测** (2026-12-02):
| 接口 | 用途 | 实测 |
|---|---|---|
| `hq.sinajs.cn/list=<代码逗号分隔>` | 实时快照 (现价/昨收/高低/量/额/时间) | 单批 **400 只** 0.42s; 全主板非ST 3053 只 = 8 请求 1.5s, 成功率 100%; **无分钟级限频** |
| `quotes.sina.cn/.../getKLineData?scale=5` | 5min K线 (含成交额) | datalen 上限 1970 根 ≈ **只回溯 42 个交易日**; **只拉 48 根就够** (一个完整交易日的 bar 数, 接口返回最近 N 根 → 48 永远覆盖当日全部) |

**5min K 线拉多少根 (2026-12-02 实测)**: `datalen=48` → 返回 48 根全是当日 (09:35~15:00),
当日 VWAP 与 `datalen=200` **完全一致** (29.4471 / 13.9750 两票验证), 但流量 **6.6 KB vs 27.3 KB (省 76%)**,
耗时 0.14s vs 0.25s。→ 用 `MINUTE_BARS_PER_DAY = 48`, 别拉 200 根。

**⚠️ 不重试** (2026-12-02 用户定): 失败即跳过, 但**必须打印警告** —— 静默少一批 = 静默漏票。
连带修正: 分钟线拉不到时占比记 **0.0 = 判定不通过** (fail closed), 不能记 1.0 当通过。

**编码坑**: 返回是 **GBK** (中文名乱码) → 必须 `decode('gbk', errors='ignore')`。
**字段序**: 0 名 / 1 今开 / 2 昨收 / 3 现价 / 4 最高 / 5 最低 / 8 量(股) / 9 额(元) / 30 日期 / 31 时间。

**关键设计: 先本地过滤再发请求** (用户拍板「你先过滤再发请求」):
本地日线 + stk_factor 先过「主板非ST + 昨收市值 47~210亿(放宽) + 近20日涨停」→ 894 只
→ 只对这 894 只发快照 (400/批 = **3 个请求 1.2s**), 而不是扫全市场 3053 只。
市值区间要**放宽 5%**: 盘中涨 5% 会把 200 亿的票推出区间, 用昨收市值算必须留余量。

**单位坑** (算错会全盘皆错):
- `stock_basic.total_share / float_share` 单位 = **万股**; `daily.vol` = **手**; `daily.amount` = **千元**
- 新浪快照 `vol` = **股**, `amount` = **元**
- 换手率 = 快照量(股) / (float_share × 1e4) × 100
- 市值(亿) = total_share(万股) × 价格 / 1e4
- 日均价 VWAP = amount × 10 / vol (千元/手); **用新浪 5min 交叉验证分毫不差** ✅

**✅ 例外边界** (用户 2026-12-02 拍板「这个可以例外」):
1. 只放行 `tools/storage/sources/sina.py` + `tools/storage/late_session_scan.py` (守门员白名单)
2. **回测仍 0 网络**走本地 parquet —— 实盘用网络, 回测不用, 两者共用同一套筛选函数
3. 新浪数据**不落 `data/history/`** —— 历史只认 sync 落的 parquet
4. 业务层 (analysis/render/factors/batch) 一律 0 网络, 不许 import 新浪

**apply when:** 任何"要盘中/实时数据"的场景 (tushare 只有盘后数据);
任何"全市场扫描太贵"的优化 (先本地粗筛再发请求, 894 → 3 请求)。

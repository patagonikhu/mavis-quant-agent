---
name: t-sync-data
description: 唯一数据同步入口. 8 个正交 flag. **--auto 默认行为 = 智能检测 stale, 只跑需跑的 (含 ETF + 申万行业指数)**, 显式传 flag = 强跑那一项. **末尾输出 tushare 网络请求统计**. 触发词: "同步数据"、"拉K线/财务"、"sync cache"、"sync 一下".
user-invocable: true
allowed-tools:
  - Bash

> 📐 代码组织: [`architecture.md`](../../architecture.md)
> 📐 决策框架: [`.claude/skills/_shared/analysis_framework.md`](../_shared/analysis_framework.md)
> 📐 新 Strategy: [`strategy_recipe.md`](../../strategy_recipe.md)

> **单一事实源:** 8 个正交 flag / 3 范围 flag / 3 行为 flag / ETF + 申万行业指数说明 全部在 `tools/storage/sync.py` 模块顶部 docstring + `--help`。SKILL.md 只保留"啥时候用 + 跑最小例子 + 关键约束"。

## 啥时候用

- 跑任何 read-only skill 前的**前置依赖**(K 线每日新)
- 数据 stale 时(看 docs/skills-output/.../*.md 报错"请先 /t-sync-data")
- 想批量加 ETF 段时

## 跑

```bash
# 默认 (推荐, = --auto 智能检测, 含 ETF, 末尾输出网络统计)
bash tools/with_venv.sh python -m tools.storage.sync

# 看所有 flag + 帮助
bash tools/with_venv.sh python -m tools.storage.sync --help

# 一键 (--kline --stock-basic --financials 一起跑, 最常用)
bash tools/with_venv.sh python -m tools.storage.sync --all-data

# 显式拉单段 + 指定范围
bash tools/with_venv.sh python -m tools.storage.sync --all --financials
bash tools/with_venv.sh python -m tools.storage.sync --codes 002371
bash tools/with_venv.sh python -m tools.storage.sync --period 20251231 --financials

# 看现状 (不拉)
bash tools/with_venv.sh python -m tools.storage.sync --status

# 强刷 stale
bash tools/with_venv.sh python -m tools.storage.sync --auto-force
```

## 关键约束

- **唯一允许网络的 skill**(其他全部 0 网络,走 DataStore)
- **写盘唯一路径**: `tools.storage.sync`,业务层不直连 db/网络
- **2026-11-11 删 `--ths`**: 白名单源已不存在(10-14 起死段), 18 份概念数据停在 2026-10-08 纯存档
- **`--etf` 随 --auto 默认跑**(日增量幂等,已最新秒返回);fund_basic 月级缓存 30 天
- `--auto` 是默认行为:不传任何 sync flag 时隐式走
- **`--sw-index` 随 `--auto` 默认跑**(跟 `--etf` 同款):申万行业指数是行业威科夫 stage 的数据源, 每天都要更新
  - 行业分类 `index_classify(SW2021, L2)` → 134 个二级行业;行业日线 `sw_daily` → **按年份 1 文件** (`kline/2026.parquet` 等, 不用 1 行业 1 文件)
  - 同步逻辑 = **检测缺口 → 批量拉 1 次 → 校验覆盖 → 没覆盖的按 ts_code 单独补** (没有"首次/以后"两套)
  - 日常增量 1 次请求;首次 1+N 次 (N=缺口行业数)
  - 已知坑:134 个 L2 里只有 124 个在服务端批量覆盖内;9 个申万没发数据(记入无数据名单,30 天不重试);
    `801011 林业Ⅱ` 2021-12 停更(按"该指数可得上限"判定,不会反复空拉)
- **`--moneyflow` (2026-11-19 加, 独立数据源)**: 个股资金流 (tushare moneyflow)
  - **1 次 REST call 拉全市场一天** (实测 5580 行 / 0.44s) → 落盘 `data/history/moneyflow/{YYYYQN}.parquet` (12 列)
  - **随 `--auto` 默认跑** (2026-11-19 用户拍板): 每天 1 个交易日 1 次 call, 增量窗口 = 已完成日 + 30 天余量 (重拉半拉日)
  - 常用: `--moneyflow` (补增量) / `--moneyflow-start 20211008` (指定回补起点) / `--moneyflow-force` (重拉)
  - ⚠️ **只做查询/研究用, 不进任何判定投票** (原 2026-10-28 删除 fflow 的理由依然成立)
  - ⚠️ **必须按 trade_date 拉, 不能按 ts_code 拉** (按票拉 = 5580 call/天, 贵 5580 倍)
  - ⚠️ 单次服务端上限 **6000 行 = 硬截断且静默丢数据** → 引擎已自动分页
- **L3 三级行业 (2026-11-12 加)**: 个股报告「行业威科夫」列要显示**三级**行业 → 需要 L3 指数 K 线  - `--sw-index-level L3` (或 `both`) 拉 L3; 分类表改成**多 level 共存** (L1/L2/L3 各一次 index_classify, 合并进同一 parquet)
  - **`--sw-l3-scope needed` (默认) = 按需**: 只拉**会出个股报告的票**涉及的 L3
    (watchlist 全部票 + `docs/` 下已有个股报告的票) —— 2026-11-12 实测 139 个 L3 vs 全量 337 个
    → **请求数 139 vs 337**。`--sw-l3-scope all` 才拉全量。
  - 增量的边际成本 = 新出现的行业数 (每行业 1 次请求, 单拉一次拿全历史)
  - 已知坑: **15 个 L3 申万根本没发指数日线** (单拉返空 + 本地也无历史, 记入无数据名单) → 那些行业整列显示「—」;
    同 L2 的 9 个, 是**数据源限制**, 不是拉法问题
  - **「无数据名单」的两条证据** (2026-11-18 加, 误伤过一次 132 个行业):
    服务端应答 EMPTY **且** 本地 `sw_index/kline` 里这个 code **0 行** → 申万真没发;
    只要**本地有历史** → 以前拉到过, 现在拉空 = 服务端临时故障 → **绝不记名单** (记了 = 30 天冷却 → 真数据永久缺失)
    → 名单里某条一旦本地出现数据, 会自动移出名单
- **行业威科夫 cache 只有本 skill 能写** (2026-11-12):
  - 落盘 `data/cache/industry_wyckoff/<YYYY>.parquet`;**唯一写者 = 本 skill 的 `_refresh_industry_wyckoff_cache()`**
  - 其他 skill / 脚本**只读不写** —— **查不到就不显示** (渲染成「—」, 空列就是"cache 没同步"的信号),
    不会悄悄自己算 (所以分析侧永远单线程写, 不用文件锁)
  - 机器强制: 守门员第 5 项 `cache-writer` 扫全仓, 除 sync 外碰写入口 = 违规
  - 补算触发时机: `--sw-index` 跑完 (无论有没有数据缺口) 都会补一遍缺的日期
  - **cache 概况每跑必打** (行数 / 行业数 / 数据区间 / 最新交易日 / 每行业天数)

## 🚫 本 skill 不做什么 (越界 = 违规)

> **用户说 `/t-sync-data` = 只拉数据。拉完就停, 输出同步结果, 结束。**
> "SKILL.md 没禁止" ≠ "可以做" —— 没写禁令的地方一律不做, 别拿"顺手"当理由。

| ❌ 别做 | 为什么 |
|---|---|
| **不跑任何分析 / 报告** | `t_analyze_one` / `t_analyze_all` / `factor_5y` / `a2m` 扫描 / `blowout` / `backtest` 全都不属于同步 |
| **不因为"上游数据变新"就重跑别的 skill** | 同步更新了 K 线, **不等于**授权你重跑依赖它的分析。发现某份报告数据旧了 → **报告给用户**("X 的数据已更新到 Y, 旧报告用的是 Z, 要重跑吗?"), **等用户答**, 不自己动手 |
| **不 retry 已知的返空** | `stk_factor_pro` 当日返空 = 正常 T-1 滞后 (lessons 02-data-sync 第 3 条), 次日 `--auto` 会自动补。**不要**单独 `--stk-factor` 重试, **不要** `--auto-force` |
| **不改 watchlist.json 的内容** | 同步只管数据落盘; watchlist 增删是 `/t-finance-earnings-blowout` 的活 |

> 通用原则见 CLAUDE.md「Skill 越界铁律」: 不改代码只报告 / 不追加用户没要的 flag / 不自己跑 sync。

**📤 输出契约** (跑完 stdout 里就有, **别再去 grep md / 重算一遍**):
- stdout 末尾已有「🌐 网络请求统计」+「📊 本地数据新鲜度」
- **📊 行业威科夫 cache** 块 (2026-11-12 加): 行数 / 行业数 / **数据区间 (起止日期)** /
  **最新交易日 (含跟行业 K线 和今天的对比)** / 每行业天数分布 —— 缺数据一眼看得出
- `--status` 同样带这个块 (看现状不拉数据时用)
- **不用再跑 `--status` 复查** —— 那是重复劳动
- `stk_factor_pro` 当日返空是正常的 T-1 滞后, 不要再单独 retry

## 跑后验证

```bash
# 看现状 + 末尾自动输出网络统计
bash tools/with_venv.sh python -m tools.storage.sync --status | head -50
```

## 相关

- 分析 skill (read-only): `/t-analyze` / `/t-finance-earnings-blowout` / `/t-backtest` / `/t-guardrail`

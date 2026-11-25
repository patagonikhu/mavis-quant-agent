"""
batch_backtest.py — 信号回测引擎 (SQLite 缓存版)

缓存优先 (2026-11-25 更正: 回测**只读** cache, 不重算不写):
  1. 查 SQLite → 命中则直接读
  2. 缺失的日期**不补算** → 想要全量数据先跑: tools.storage.sync --cache
  ⚠️ cache 只存 wy_stage, 过期判据是 kline_hash → **改判定口径后 cache 不会自动失效**,
     必须 warmup_cache(full=True) 重建, 否则回测测的是旧口径。

交易口径 (2026-11-19 用户拍板; 2026-11-25 用户拍板调参, 见 tools/analysis/trade_simulator.py):
  - 入场后 N 个交易日内, 盘中最高价触及 +止盈% → 止盈成交
  - 入场后 N 个交易日内, 盘中最低价触及 -止损% → 止损成交
  - 浮盈峰值达 +激活% 后转保护模式: 保护价 = 入场价 × (1 + 峰值浮盈 × 回撤比例)
    盘中最低价跌破保护价 → 移动止损成交 (锁住浮盈)
  - 浮盈达 +分批止盈% → 先卖一半落袋, 剩余仓位止损上移到成本价 (保本)
  - 浮盈达 +观察激活% → 次日起看「苗头不对」(收盘价判定), 满足就走
  - 都未触及 → 第 N 个交易日收盘价平仓 (到期)
  - 同日双触 → 保守按止损
  - 胜率 = 实际盈亏 > 0 的比例
  ⛔ 不用「未来 N 天最高涨幅」当收益 (先跌 20% 再涨 50% 拿不到 +50%)
  ⚠️ 止盈/止损与三个「小止盈」参数必须**同比例** —— 只放大止盈而小止盈不动,
     策略会退化成「赚 2% 就跑」(实测: 止盈 +10% + 小止盈仍 2% → 胜率虚高到 71.4%
     但均收益从 +0.28% 掉到 +0.20%)。2026-11-25 用户拍板: 三者一起放到 5%。

样本口径 (2026-11-19 用户拍板): **只测行业龙头** (SW2021 L3)
  - --industry-leader-rank 3 (默认): 总市值名次 AND 流通市值名次 都 ≤ 3
  - --industry-leader-pctile 10: 总市值分位 ≤ 10% (与名次口径互斥)
  - --industry-leader-rank 0: 不过滤 (全池都测)
  ⚠️ 排名用当前 120 交易日窗口 → 过滤历史 = 未来函数偏差 (略偏乐观)

信号口径:
  - --signal Markup: 当前 stage = Markup 的**每一天**都算一次交易 (持续买入)
  - --transition loose|strict: **A→M 转变日**才建仓
      loose : 前一交易日 stage ≠ Markup 且当日 = Markup
      strict: 前一交易日 = Accumulation 且当日 = Markup
    (--transition 与 --signal 互斥; --first-transition-only 每票只取第一次转变)

信号过滤 (2026-11-25 加, **默认开**):
  - V13 严判: 最近 40 根 (含当日) Markup 占比 < 10% (允许 ≤3 根) —— 跟
    tools/batch/wyckoff_a2m_scan.py 同口径, 排除「反复 M」假突破。--no-v13 可关。
    实测 (5 年 / 行业双前三 884 只): 不加 39,042 笔 / 均收益 +0.46% (每票平均触发
    47 次, 信号高度不独立) → 加了 6,777 笔 / 均收益 +0.74% (被砍掉的那 82% 质量更差)。

用法 (默认值即 C 组口径, 2026-11-25 用户拍板):
  python tools/batch/batch_backtest.py --signal Accumulation --days 20
  python tools/batch/batch_backtest.py --signal Markup --signal Distribution --days 20
  python tools/batch/batch_backtest.py --signal Accumulation --all --industry-leader-pctile 10
  python tools/batch/batch_backtest.py --transition loose --all --days 20

可用信号 (2026-11-09): Accumulation / Markup / Distribution / Markdown (走 wy_stage 列)
已下线: 子事件 (Spring/LPS/EVR/SOS/...) 与 boll: / bbw: 前缀 (缓存列已删, 传入即报错)
"""
import argparse, datetime, os, sys, time

_root = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, _root)

from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

# ── 参数解析 ──────────────────────────────────────────────
ap = argparse.ArgumentParser(description="信号回测引擎 (止盈止损双边)")
ap.add_argument("--signal", action="append", dest="signals", default=[],
                help="信号 (可多次, AND). 例: --signal Spring --signal LPS")
ap.add_argument("--transition", choices=["loose", "strict"], default=None,
                help="A→M **转变日**信号 (与 --signal 互斥): "
                     "loose=前一日 stage≠Markup 且当日=Markup; "
                     "strict=前一日=Accumulation 且当日=Markup")
ap.add_argument("--first-transition-only", action="store_true",
                help="每只票只取**第一次** A→M 转变 (其余转变不回测)")
ap.add_argument("--days", type=int, default=20, help="最长持有交易日 (默认20)")
ap.add_argument("--target", type=float, default=10.0,
                help="止盈%% (默认10%%; 与三个小止盈参数同比例, 见文件头「交易口径」)")
ap.add_argument("--stop", type=float, default=5.0,
                help="止损%% (默认5%%; 同上)")
ap.add_argument("--trailing-activate", type=float, default=5.0,
                help="移动止损激活阈值%%: 浮盈峰值达该值后进入保护模式 "
                     "(默认5%%; 0=不启用, 只用固定止损)")
ap.add_argument("--trailing-drawdown", type=float, default=0.5,
                help="移动止损回撤比例: 从浮盈峰值回撤多少就卖 (0.5=回撤一半)")
ap.add_argument("--partial-take-profit", type=float, default=5.0,
                help="分批止盈触发值%%: 浮盈达该值先卖一部分 (默认5%%; 0=不启用)")
ap.add_argument("--partial-size", type=float, default=0.5,
                help="分批止盈时卖出多少比例 (0.5=卖一半; 剩余仓位止损移到成本价)")
ap.add_argument("--observe-activate", type=float, default=5.0,
                help="观察期激活值%%: 浮盈达该值后**次日**起看「苗头不对」(默认5%%; 0=不启用)")
ap.add_argument("--observe-exit", choices=["ma_break", "down_day", "breakeven"],
                default="ma_break",
                help="「苗头不对」的判定 (按收盘价): ma_break=跌破MA5 / down_day=连涨中断 / "
                     "breakeven=跌回成本价")
ap.add_argument("--entry", choices=["next_open", "signal_close"], default="next_open",
                help="入场口径: next_open=信号次日开盘 (默认) / signal_close=信号当日收盘")
ap.add_argument("--industry-leader-rank", type=int, default=None,
                help="只测行业龙头: 行业内总市值名次 AND 流通市值名次 都要 ≤ 该值 "
                     "(默认 3 = 行业前三名; 0=不过滤, 全池都测)")
ap.add_argument("--industry-leader-pctile", type=float, default=None,
                help="只测行业龙头 (分位口径, 与 --industry-leader-rank 互斥): "
                     "行业内总市值分位 ≤ 该 %% (默认不用)")
ap.add_argument("--lookback", type=int, default=5, help="回看年数 (默认5)")

ap.add_argument("--codes", nargs="+", default=None)
ap.add_argument("--all", action="store_true", help="全watchlist")
ap.add_argument("--portfolio", action="store_true", help="仅持仓")
ap.add_argument("--write-md", action="store_true")
ap.add_argument("--workers", type=int, default=4, help="并发数 (默认4)")
ap.add_argument("--no-cache", action="store_true", help="跳过缓存，强制重算")
ap.add_argument("--no-v13", action="store_true",
                help="关掉 a2m V13 严判过滤 (默认**开**): 最近 40 根 (含当日) Markup 占比 < 10%%, "
                     "跟 wyckoff_a2m_scan 同口径, 排除'反复 M'假突破。"
                     "⚠️ 关掉时 5 年里每只票平均触发 47 次 A→M 转变, 信号高度不独立 → "
                     "实测 39,042 笔 / 均收益 +0.46% (虚胖); 开着 6,777 笔 / 均收益 +0.74%")
args = ap.parse_args()

if not args.signals and not args.transition:
    print("❌ 需指定 --signal (当前 stage) 或 --transition (A→M 转变日)"); sys.exit(1)
if args.signals and args.transition:
    print("❌ --signal 与 --transition 互斥 (前者判「当前 stage」, 后者判「stage 转变」)")
    sys.exit(1)

# ── 可用信号 ──────────────────────────────────────────────
# 唯一还能用的: 阶段信号 (走 wy_stage 列, 2026-11-09 保留)
STAGE_SIGNALS = ("Accumulation", "Markup", "Distribution", "Markdown")

# ── 已下线信号 (响亮失败, 不静默 0 命中) ──────────────────
# 2026-11-09: analysis_cache 删 14 列 (威科夫 12 + 估值 2) → 子事件无数据可读;
#   且原列名 (wy_lps 等) 本就跟库内 (wy_has_lps) 对不上 → 此前一直恒 0 命中。
# 2026-09-22: boll_bpct / boll_bwidth 列已删 → boll: / bbw: 前缀同样无数据。
# 「查不了」不等于「没命中」→ 参数校验期直接报错退出。
_DEAD_SE_SIGNALS = {
    "Spring":            "子事件缓存列 2026-11-09 已删 (且原列名 wy_spring 与库内 wy_has_spring 不一致, 此前一直恒 0 命中)",
    "LPS":               "同上 (wy_lps / wy_has_lps)",
    "EVR":               "同上 (wy_evr / wy_has_evr)",
    "SOS":               "同上 (wy_sos / wy_has_sos)",
    "Compression":       "同上 (wy_compression / wy_has_compression)",
    "TrendPullback":     "同上 (wy_trendpullback / wy_has_trend_pullback)",
    "MarkupEntry":       "同上 (wy_markup_entry / wy_has_markup_entry)",
    "DistributionStart": "同上 (wy_distributionstart / wy_has_distribution_start)",
    "UTAD":              "同上 (wy_utad / wy_has_utad)",
}


def _validate_signals(signals: list[str]):
    """白名单校验: 只有阶段信号可用, 其余一律报错 (白名单外 = 「查不了」, 不能静默 0 命中)"""
    bad = []
    for sig in signals:
        s = sig.strip()
        if s in STAGE_SIGNALS:
            continue
        if s in _DEAD_SE_SIGNALS:
            bad.append((s, _DEAD_SE_SIGNALS[s]))
        elif s.startswith("boll:") or s.startswith("bbw:"):
            bad.append((s, "boll_bpct / boll_bwidth 列 2026-09-22 已删"))
        else:
            bad.append((s, "未知信号 (本引擎只支持阶段信号)"))
    if bad:
        print("❌ 以下信号不可用 (缓存列已删除或不支持, 不是「没命中」而是「查不了」):")
        for s, why in bad:
            print(f"   - {s}: {why}")
        print(f"   可用信号: {' / '.join(STAGE_SIGNALS)} (走 wy_stage 列)")
        sys.exit(1)


_validate_signals(args.signals)

if args.no_cache:
    print("⚠️  --no-cache 当前未实现重算 (rows 恒空) → 本次结果必然 0 命中, 别当结论用")

# ── 数据加载 ────────────────────────────────────────────────
t0 = time.time()
from tools.storage.store import DataStore
from tools.storage.caches.analysis import get_cached, get_stats

ds = DataStore()

if args.all:
    # --all: db 里有 cache 的所有股票 (2026-09-03 v6.2.1 改: 走 caches/analysis 接口)
    from tools.storage.caches.analysis import get_cached_codes
    CODES = sorted(get_cached_codes())
    print(f"--all: cache 全部 {len(CODES)} 只")
elif args.codes:
    CODES = args.codes
else:
    wl = DataStore.load_watchlist()["stocks"]
    CODES = [s["code"] for s in wl if s.get("list_type") == "持仓"]

# ── 龙头过滤 (2026-11-19 用户: 「回测只测龙头, 杂毛没意义」) ──
def _filter_industry_leaders(codes: list[str], rank_thr: int, pctile_thr: float) -> list[str]:
    """只留行业龙头 (L3, SW2021)。

    名次口径 (rank_thr > 0): 总市值名次 AND 流通市值名次 都要 ≤ rank_thr
    分位口径 (pctile_thr > 0): 总市值分位 ≤ pctile_thr %
    判定不了行业地位 (不在成分表 / 窗口末日没市值) → 剔除 (跟 a2m strict 档同口径)

    ⚠️ 排名用**当前**窗口 (最近 120 交易日) → 拿它过滤 5 年历史 = 未来函数偏差:
       当年龙头但现在衰落的票被剔, 当年杂毛但现在龙头的票被留 → 结果略偏乐观。
    """
    from tools.analysis.industry_position import (
        compute_industry_market_cap_ranks,
        is_industry_leader,
        is_industry_leader_by_percentile,
    )
    if not codes:
        return []
    pos_map = compute_industry_market_cap_ranks(codes)
    kept, n_unknown = [], 0
    for c in codes:
        pos = pos_map.get(c)
        if not pos:
            n_unknown += 1
            continue
        if rank_thr > 0:
            ok = is_industry_leader(pos, rank_thr)
        else:
            ok = is_industry_leader_by_percentile(pos, pctile_thr)
        if ok:
            kept.append(c)
    if n_unknown:
        print(f"⚠️  {n_unknown} 只判定不了行业地位 (不在 SW2021 成分表 / 窗口末日没市值) → 已剔除")
    return kept


if args.industry_leader_rank is not None and args.industry_leader_pctile is not None:
    print("❌ --industry-leader-rank 与 --industry-leader-pctile 互斥 (名次 vs 分位, "
          "同时生效 = 门槛含义随行业规模漂移) → 只留一个")
    sys.exit(1)

# 门槛解析: 两个都没传 → 默认「行业前三名」(名次口径双市值)
if args.industry_leader_pctile is not None:
    leader_rank, leader_pctile = 0, args.industry_leader_pctile
elif args.industry_leader_rank is not None:
    leader_rank, leader_pctile = args.industry_leader_rank, 0.0
else:
    leader_rank, leader_pctile = 3, 0.0

if leader_rank > 0 or leader_pctile > 0:
    _before = len(CODES)
    CODES = _filter_industry_leaders(CODES, leader_rank, leader_pctile)
    _gate = (f"行业总市值+流通市值名次 ≤ {leader_rank}"
             if leader_rank > 0
             else f"行业总市值分位 ≤ {leader_pctile}%")
    print(f"龙头过滤 ({_gate}): {_before} → {len(CODES)} 只")
    print("⚠️  排名用当前 120 交易日窗口 → 过滤 5 年历史存在未来函数偏差 (略偏乐观)")
else:
    print(f"龙头过滤: 关闭 (全池 {len(CODES)} 只)")

_trailing_desc = (f"移动止损 ≥{args.trailing_activate}% 后回撤 {int(args.trailing_drawdown*100)}%"
                  if args.trailing_activate > 0 else "无移动止损")
_partial_desc = (f"分批止盈 ≥{args.partial_take_profit}% 卖 {int(args.partial_size*100)}%"
                 if args.partial_take_profit > 0 else "无分批")
_observe_desc = (f"观察期 ≥{args.observe_activate}% 次日起 {args.observe_exit}"
                 if args.observe_activate > 0 else "无观察期")
print(f"[{len(CODES)} 只] 回看 {args.lookback}y | 持有 ≤{args.days}d | 止盈 {args.target}% | "
      f"止损 {args.stop}% | {_trailing_desc} | {_partial_desc} | {_observe_desc} | 入场 {args.entry}")
if args.transition:
    _sig_desc = (f"A→M 转变日 ({args.transition}"
                 f"{', 每票只取第一次' if args.first_transition_only else ''})")
else:
    _sig_desc = str(args.signals)
print(f"信号: {_sig_desc}")
print(f"缓存: {'停用' if args.no_cache else '启用'}")

# ── AnalysisResult → dict 标准化 ───────────────────────────
def _result_to_row(r) -> dict:
    """把 AnalysisResult 或 dict 统一转成 dict（兼容两种来源）"""
    if isinstance(r, dict):
        return r
    raw = getattr(r, "raw", None) or {}
    wy = raw.get("wyckoff", {}) or {}

    se = wy.get("sub_events", [])
    se_names = {e.get("name") for e in se} if isinstance(se, list) else set()

    return {
        "wy_stage":        wy.get("stage"),
        "wy_spring":       1 if "Spring" in se_names else None,
        "wy_lps":          1 if "LPS" in se_names else None,
        "wy_evr":          1 if "EVR" in se_names else None,
        "wy_sos":          1 if "SOS" in se_names else None,
        "wy_compression":  1 if "Compression" in se_names else None,
        "wy_trendpullback": 1 if "TrendPullback" in se_names else None,
        "wy_markup_entry": 1 if "MarkupEntry" in se_names else None,
        "wy_distributionstart": 1 if "DistributionStart" in se_names else None,
        "wy_utad":         1 if "UTAD" in se_names else None,
    }


# ── 信号匹配 ─────────────────────────────────────────────────
# 2026-11-09: 子事件 (Spring/LPS/...) 与 boll:/bbw: 信号已下线 (缓存列已删),
#   在参数校验期拦截; 此处只剩阶段信号。


def match_signal(row, signals: list[str]) -> bool:
    """在标准化 dict row 上匹配信号 (仅阶段信号)"""
    for sig in signals:
        sig = sig.strip()
        if sig not in STAGE_SIGNALS:
            return False
        if row.get("wy_stage") != sig:
            return False
    return True


# ── 单只回测 ────────────────────────────────────────────────
def backtest_one(code: str):
    t1 = time.time()
    ctx = ds.get_ctx(code)
    if not ctx.kline:
        return code, [], time.time() - t1, False, 0

    kline = ctx.kline
    cutoff = kline[-1]["trade_date"]
    cutoff_dt = datetime.datetime.strptime(cutoff[:8], "%Y%m%d")
    lookback_dt = cutoff_dt - datetime.timedelta(days=args.lookback * 365)
    lookback_str = lookback_dt.strftime("%Y%m%d")
    kline = [k for k in kline if k["trade_date"] >= lookback_str]

    dates = [k["trade_date"].replace("-", "")[:8] for k in kline]
    date_to_idx = {d: i for i, d in enumerate(dates)}

    # ── 缓存优先（回测只读, 不写不重算）────────────────────
    rows = {}
    from_cache = False
    if not args.no_cache:
        cached = get_cached(code, dates)
        if cached:
            from_cache = True
            rows = cached
        # 缺失的日期不重算（回测是只读, 重算会触发 SQLite 写锁竞争）
        # 想要全量数据请先跑: tools.storage.sync --cache

    # 匹配信号 → 按路径模拟交易 (止盈 / 止损 / 到期)
    from tools.analysis.trade_simulator import simulate_trade
    from tools.analysis.analysis_result_signals import is_markup_transition

    def _v13_m_ratio_ok(idx: int) -> bool:
        """a2m V13 核心过滤 (2026-11-25 加): 最近 **40 根** (含当日) 的 Markup 占比 < 10%。

        跟 tools/batch/wyckoff_a2m_scan.py::_process_one 的 V13 严判同口径:
          m_window_size = min(40, len(stages))
          m_ratio = 最近 40 根里 Markup 根数 / m_window_size
          m_ratio >= 0.10 → 排除 (反复 M 的假突破)

        ⚠️ 不加这道过滤时, 5 年里每只票平均被判定为 A→M 转变 **47 次**
           (实测 884 只行业龙头: 41,336 笔 vs 加 V13 后 7,381 笔, 砍掉 82%) →
           信号高度不独立, 胜率/均收益的统计置信度远低于表面笔数。
        """
        lo = max(0, idx - 39)
        win = [rows.get(dates[j], {}).get("wy_stage") for j in range(lo, idx + 1)]
        m_cnt = sum(1 for s in win if s == "Markup")
        return m_cnt / len(win) < 0.10

    def _is_transition_day(idx: int, mode: str) -> bool:
        """A→M 转变日判定 (需前一根 K 线的 stage; 前一根没缓存 → 判定不了 → 不算)"""
        cur = rows.get(dates[idx])
        if cur is None:
            return False
        prev = rows.get(dates[idx - 1]) if idx > 0 else None
        prev_stage = prev.get("wy_stage") if prev is not None else None
        if not is_markup_transition(prev_stage, cur.get("wy_stage"), mode):
            return False
        if args.no_v13:
            return True
        return _v13_m_ratio_ok(idx)

    trades = []
    skipped = 0
    for d in dates:
        idx = date_to_idx.get(d)
        if idx is None:
            continue
        if args.transition:
            if not _is_transition_day(idx, args.transition):
                continue
        else:
            r = rows.get(d)
            if r is None or not match_signal(r, args.signals):
                continue
        trade = simulate_trade(
            kline, signal_index=idx,
            holding_days=args.days,
            take_profit_pct=args.target,
            stop_loss_pct=args.stop,
            entry_mode=args.entry,
            trailing_activation_pct=args.trailing_activate,
            trailing_drawdown_ratio=args.trailing_drawdown,
            partial_take_profit_pct=args.partial_take_profit,
            partial_take_profit_ratio=args.partial_size,
            observe_activation_pct=args.observe_activate,
            observe_exit_mode=args.observe_exit,
        )
        if trade is None:
            skipped += 1          # 剩余 K线不足持有期, 无法模拟 (尾部信号)
            continue
        trade["code"] = code
        trade["signal_date"] = d
        trades.append(trade)
        if args.transition and args.first_transition_only:
            break                # 每票只取第一次 A→M 转变

    return code, trades, time.time() - t1, from_cache, skipped


# ── 并发执行 ────────────────────────────────────────────────
print(f"并发 {args.workers} worker ...")
results_all = []
done = 0
cached_count = 0
skipped_total = 0
t_run0 = time.time()
last_print = t_run0
report_every = max(1, len(CODES) // 10)  # 至少打 10 次进度

with ThreadPoolExecutor(max_workers=args.workers) as ex:
    futs = {ex.submit(backtest_one, code): code for code in CODES}
    for fut in as_completed(futs):
        code, trades, elapsed, from_cache, skipped = fut.result()
        results_all.extend(trades)
        skipped_total += skipped
        done += 1
        if from_cache:
            cached_count += 1
        tag = "📦" if from_cache else "⚡"
        # 进度：每 10% 或每 5 秒打印
        now = time.time()
        if done % report_every == 0 or now - last_print > 5:
            elapsed_total = now - t_run0
            rate = done / elapsed_total
            eta = (len(CODES) - done) / rate if rate > 0 else 0
            print(f"  [{done}/{len(CODES)}] {tag} {code} +{len(trades)}笔 | {elapsed_total:.0f}s ETA={eta:.0f}s", flush=True)
            last_print = now

# ── 统计 (胜率 = 实际盈亏 > 0) ──────────────────────────────
from tools.analysis.trade_simulator import summarize_trades

summary = summarize_trades(results_all)

print(f"\n{'='*60}")
print(f"信号: {_sig_desc}")
print(f"回看 {args.lookback}y | 持有 ≤{args.days}d | 止盈 {args.target}% | 止损 {args.stop}% | 入场 {args.entry}")
print(f"逐日扫描 | 成交: {summary.get('total', 0)} 笔 | 缓存命中: {cached_count}/{len(CODES)} 只")
print(f"缓存状态: {get_stats()}")
if skipped_total:
    print(f"⚠️ 跳过 {skipped_total} 个信号 (尾部剩余K线不足 {args.days} 个交易日, 无法模拟) —— 分母已剔除")

if results_all:
    print(f"离场构成: 止盈 {summary['take_profit_count']} 笔 ({summary['take_profit_rate']}%) | "
          f"止损 {summary['stop_loss_count']} 笔 ({summary['stop_loss_rate']}%) | "
          f"移动止损 {summary['trailing_stop_count']} 笔 ({summary['trailing_stop_rate']}%) | "
          f"苗头不对 {summary.get('observe_exit_count', 0)} 笔 ({summary.get('observe_exit_rate', 0)}%) | "
          f"到期平仓 {summary['expired_count']} 笔 ({summary['expired_rate']}%)")
    print(f"胜率(实际盈亏>0): {summary['win_rate']}% ({summary['win_count']}/{summary['total']})")
    if summary.get("partial_count"):
        print(f"其中分批落袋: {summary['partial_count']} 笔 ({summary['partial_rate']}%)")
    print(f"均收益: {summary['avg_return']:+.2f}% | 中位: {summary['median_return']:+.2f}% | "
          f"最大: {summary['best_return']:+.2f}% | 最小: {summary['worst_return']:+.2f}%")
    print(f"平均盈利: {summary['avg_win']:+.2f}% | 平均亏损: {summary['avg_loss']:+.2f}%")
    print(f"平均持有: {summary['avg_holding_days']} 天 | "
          f"平均最大浮盈: {summary['avg_max_gain']:+.2f}% | 平均最大浮亏: {summary['avg_max_drawdown']:+.2f}%")

    print(f"\n明细 ({len(results_all)} 笔):")
    for t in sorted(results_all, key=lambda x: x["signal_date"]):
        flag = "✅" if t["return_pct"] > 0 else "❌"
        print(f"  {t['signal_date']} {t['code']:8s} @{t['entry_price']:7.2f} → "
              f"{t['exit_date']} @{t['exit_price']:7.2f} {t['return_pct']:+6.2f}% "
              f"{t['exit_reason_label']}({t['holding_days']}d) {flag}")

    if args.write_md:
        sig_str = "_".join(s.replace(" ", "_") for s in args.signals)
        sig_label = " + ".join(args.signals)
        md = [f"# 回测报告: {sig_label}\n\n"]
        md.append(f"| 指标 | 值 |\n|---|---|\n")
        md.append(f"| 信号 | `{sig_label}` |\n")
        md.append(f"| 回看 | {args.lookback}年 |\n")
        md.append(f"| 最长持有 | {args.days}个交易日 |\n")
        md.append(f"| 止盈 | {args.target}% (盘中最高价触及) |\n")
        md.append(f"| 止损 | {args.stop}% (盘中最低价触及) |\n")
        md.append(f"| 移动止损 | {('浮盈峰值 ≥ ' + str(args.trailing_activate) + '% 后回撤 ' + str(int(args.trailing_drawdown * 100)) + '% 即走') if args.trailing_activate > 0 else '未启用'} |\n")
        md.append(f"| 分批止盈 | {('浮盈 ≥ ' + str(args.partial_take_profit) + '% 卖 ' + str(int(args.partial_size * 100)) + '%, 剩余止损移到成本价') if args.partial_take_profit > 0 else '未启用'} |\n")
        md.append(f"| 观察期 (苗头不对) | {('浮盈 ≥ ' + str(args.observe_activate) + '% 次日起, 收盘价满足 ' + args.observe_exit + ' 即走') if args.observe_activate > 0 else '未启用'} |\n")
        md.append(f"| 入场口径 | {args.entry} |\n")
        md.append(f"| 成交笔数 | {summary['total']} |\n")
        md.append(f"| 胜率 (实际盈亏>0) | **{summary['win_rate']}%** ({summary['win_count']}/{summary['total']}) |\n")
        md.append(f"| 止盈率 | {summary['take_profit_rate']}% ({summary['take_profit_count']}) |\n")
        md.append(f"| 止损率 | {summary['stop_loss_rate']}% ({summary['stop_loss_count']}) |\n")
        md.append(f"| 移动止损率 | {summary['trailing_stop_rate']}% ({summary['trailing_stop_count']}) |\n")
        md.append(f"| 分批落袋笔数 | {summary.get('partial_count', 0)} ({summary.get('partial_rate', 0)}%) |\n")
        md.append(f"| 到期平仓率 | {summary['expired_rate']}% ({summary['expired_count']}) |\n")
        md.append(f"| 均收益 | {summary['avg_return']:+.2f}% |\n")
        md.append(f"| 中位收益 | {summary['median_return']:+.2f}% |\n")
        md.append(f"| 最好一笔 | {summary['best_return']:+.2f}% |\n")
        md.append(f"| 最差一笔 | {summary['worst_return']:+.2f}% |\n")
        md.append(f"| 平均持有 | {summary['avg_holding_days']} 天 |\n")
        md.append(f"| 平均最大浮盈 | {summary['avg_max_gain']:+.2f}% |\n")
        md.append(f"| 平均最大浮亏 | {summary['avg_max_drawdown']:+.2f}% |\n")
        md.append(f"| 缓存命中 | {cached_count}/{len(CODES)} |\n\n")
        md.append(f"| 信号日 | 代码 | 买入价 | 离场日 | 离场价 | 离场原因 | 收益 | 持有 |\n")
        md.append(f"|---|---|---|---|---|---|---|---|\n")
        for t in sorted(results_all, key=lambda x: x["signal_date"]):
            md.append(f"| {t['signal_date']} | {t['code']} | ¥{t['entry_price']:.2f} | "
                      f"{t['exit_date']} | ¥{t['exit_price']:.2f} | {t['exit_reason_label']} | "
                      f"{t['return_pct']:+.2f}% | {t['holding_days']}d |\n")
        out = Path(f"docs/backtest-{sig_str}.md")
        out.write_text("".join(md), encoding="utf-8")
        print(f"\n📄 {out}")
else:
    print("(无命中)")

print(f"\n总耗时: {time.time()-t0:.0f}s")

#!/usr/bin/env python
"""
late_session_scan.py — 尾盘选股「实盘扫描」入口 (L1 网络层)

业务: 沪深主板尾盘进场、次日早盘冲高离场的**候选筛选器**。

⚠️ 本文件是网络层 (跟 sync 同级): 允许拉行情, 但**只读本地数据 + 只拉候选票的快照**。
   业务规则实现在 tools/analysis/late_session_screener.py (纯计算), 回测共用同一份。

流程 (先过滤再发请求):
    Step 0  本地预筛 (0 网络)
            主板非ST → 昨收市值落在放宽区间 → 近 20 交易日有过涨停
    Step 1  只对预筛结果拉实时快照 (400 只/请求)
    Step 2  用同一套筛选规则打分 → 名单
    Step 3  对候选拉当日 5 分钟 K 线, 验证「在均价线上方的时间占比」

用法:
    bash tools/with_venv.sh python -m tools.storage.late_session_scan
    bash tools/with_venv.sh python -m tools.storage.late_session_scan --save-signals
"""
from __future__ import annotations

import argparse
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

import pandas as pd

from tools.analysis.late_session_screener import (
    SCREEN_RULES,
    evaluate_rules,
    is_main_board,
    screen_candidates,
)
from tools.storage.sources.sina import (
    MINUTE_BARS_PER_DAY,
    fetch_minute_bars,
    fetch_snapshots,
    to_sina_symbol,
)
from tools.storage.store import DataStore

# ---- 本地预筛参数 ----
RECENT_LIMIT_UP_DAYS = 20       # 近 20 个交易日
AVERAGE_VOLUME_DAYS = 5         # 量比分母: 前 5 个交易日均量
MARKET_VALUE_SLACK_RATIO = 1.05  # 市值区间放宽 (盘中最多涨 5%, 昨收口径要留余量)
SNAPSHOT_BATCH_SIZE = 400


def _latest_trade_dates(daily: pd.DataFrame, count: int) -> list[str]:
    return sorted(daily["trade_date"].unique())[-count:]


def build_prefilter(daily: pd.DataFrame, stock_basic: pd.DataFrame) -> pd.DataFrame:
    """本地预筛: 主板 + 非ST + 昨收市值在区间 + 近 20 日有过涨停

    返回列: ts_code, name, total_share, float_share, previous_close,
            recent_limit_up_pct, average_volume_lot
    """
    rules = SCREEN_RULES
    market_value_low = rules["总市值下限_亿"] / MARKET_VALUE_SLACK_RATIO
    market_value_high = rules["总市值上限_亿"] * MARKET_VALUE_SLACK_RATIO

    universe = stock_basic[
        stock_basic["total_share"].gt(0)
        & stock_basic["float_share"].gt(0)
        & ~stock_basic["name"].astype(str).str.contains("ST", na=False)
    ].copy()
    # 主板过滤放这里 (不是等到 Step 2 的 rule_main_board):
    # 创业板/科创板/北交所 后面本来也会被规则 1 剔掉, 先剔掉能少发 2 个快照请求。
    universe = universe[universe["ts_code"].map(is_main_board)].copy()

    trade_dates = _latest_trade_dates(daily, RECENT_LIMIT_UP_DAYS + AVERAGE_VOLUME_DAYS + 1)
    latest_date = trade_dates[-1]
    recent_dates = trade_dates[-(RECENT_LIMIT_UP_DAYS + AVERAGE_VOLUME_DAYS):]

    # 昨收 (最新交易日收盘) → 昨收市值
    history = daily[daily["trade_date"].isin(recent_dates)].copy()
    history = history.sort_values(["ts_code", "trade_date"])
    latest_rows = history[history["trade_date"] == latest_date]
    latest_close = latest_rows.set_index("ts_code")["close"]
    candidates = universe.merge(latest_close.rename("previous_close"),
                                left_on="ts_code", right_index=True, how="inner")
    candidates["market_value_yi"] = candidates["total_share"] * candidates["previous_close"] / 1e4
    candidates = candidates[candidates["market_value_yi"].between(market_value_low, market_value_high)]

    # 近 20 个交易日的最大涨幅 → 有没有涨停
    recent_limit_up = history.groupby("ts_code")["pct_chg"] \
        .apply(lambda series: series.tail(RECENT_LIMIT_UP_DAYS).max())
    candidates = candidates.merge(recent_limit_up.rename("recent_limit_up_pct"),
                                  left_on="ts_code", right_index=True, how="left")
    candidates = candidates[candidates["recent_limit_up_pct"] >= rules["近20交易日涨停阈值_pct"]]

    # 量比分母: 最新交易日**之前** 5 个交易日的均量 (手, 不含当日)
    before_latest = history[history["trade_date"] < latest_date]
    average_volume = before_latest.groupby("ts_code")["vol"] \
        .apply(lambda series: series.tail(AVERAGE_VOLUME_DAYS).mean())
    candidates = candidates.merge(average_volume.rename("average_volume_lot"),
                                  left_on="ts_code", right_index=True, how="left")
    return candidates[["ts_code", "name", "total_share", "float_share", "previous_close",
                       "recent_limit_up_pct", "average_volume_lot", "market_value_yi"]]


def _snapshot_to_standard_frame(snapshots: list[dict], prefilter: pd.DataFrame) -> pd.DataFrame:
    """快照 + 预筛信息 → 筛选器的标准输入

    ⚠️ 昨收取**快照自带的** (fields[2]) —— 盘中跑时本地日线还没今天的收盘价,
       用本地推算会错一天。
    """
    snapshot_frame = pd.DataFrame(snapshots)
    if snapshot_frame.empty:
        return pd.DataFrame()
    snapshot_frame["ts_code"] = snapshot_frame["sina_symbol"].map(
        lambda symbol: symbol[2:] + (".SH" if symbol.startswith("sh") else ".SZ"))
    merged = prefilter.drop(columns=["previous_close"]).merge(
        snapshot_frame.drop(columns=["name"]), on="ts_code", how="inner")

    merged["volume_ratio"] = merged["traded_volume_share"] / (merged["average_volume_lot"] * 100)
    merged["turnover_rate"] = merged["traded_volume_share"] / (merged["float_share"] * 1e4) * 100
    merged["total_market_value_yi"] = merged["total_share"] * merged["price"] / 1e4

    return merged[[
        "ts_code", "name", "price", "previous_close",
        "traded_volume_share", "traded_amount_yuan",
        "volume_ratio", "turnover_rate", "total_market_value_yi", "recent_limit_up_pct",
    ]]


def scan_once(daily: pd.DataFrame, stock_basic: pd.DataFrame) -> tuple[pd.DataFrame, pd.DataFrame]:
    """跑一遍筛选 → (入选名单, 全部打分明细)"""
    prefilter = build_prefilter(daily, stock_basic)
    if prefilter.empty:
        return pd.DataFrame(), pd.DataFrame()
    symbols = [to_sina_symbol(code) for code in prefilter["ts_code"]]
    snapshots = fetch_snapshots(symbols, batch_size=SNAPSHOT_BATCH_SIZE)
    standard = _snapshot_to_standard_frame(snapshots, prefilter)
    if standard.empty:
        return pd.DataFrame(), pd.DataFrame()
    evaluated = evaluate_rules(standard)
    selected = screen_candidates(standard)
    return selected, evaluated


def compute_above_average_price_ratio(bars_today: list[dict]) -> float:
    """「在均价线上方的时间占比」: 收盘价高于当时累计均价的 K 线占比

    ⚠️ 不是「一根都不能跌破」—— 日内短暂跌破均价线是常态 (实测 48 根里常跌 3~5 根),
       严格逐根判定会把候选全筛空。占比口径才对应「全天基本都在均价线上方」。

    Args:
        bars_today: 当日 5 分钟 K 线 (按时间升序)

    Returns:
        0.0 ~ 1.0; 无有效 bar 时返回 **0.0** (fail closed = 判定不通过)
    """
    cumulative_amount = 0.0
    cumulative_volume = 0.0
    total = 0
    above = 0
    for bar in bars_today:
        cumulative_amount += bar["amount_yuan"]
        cumulative_volume += bar["volume_share"]
        if cumulative_volume <= 0:
            continue
        total += 1
        if bar["close"] >= cumulative_amount / cumulative_volume:
            above += 1
    if total == 0:
        return 0.0
    return above / total


def verify_above_average_price(selected: pd.DataFrame) -> pd.DataFrame:
    """对候选票拉当日 5 分钟 K 线, 算「在均价线上方的时间占比」

    ⚠️ 分钟线只对**候选**拉 (通常 0~12 只) —— 全市场拉不现实。
    ⚠️ 只拉 **48 根** (一个完整交易日的 5min bar 数) —— 实测 datalen=48 的当日 VWAP
       与 datalen=200 完全一致, 流量只有 1/4 (7 KB vs 27 KB)。
    ⚠️ 拉不到 (接口失败) → 占比记 0.0 = **判定不通过** (fail closed),
       不能当成「无异常 → 1.0 → 通过」。
    """
    if selected.empty:
        return selected
    ratios: dict[str, float] = {}
    failed: list[str] = []
    for code in selected["ts_code"]:
        symbol = to_sina_symbol(code)
        bars = fetch_minute_bars(symbol, scale=5, datalen=MINUTE_BARS_PER_DAY)
        today = sorted((bar for bar in bars if bar["trade_time"][:10] == _today_string()),
                       key=lambda bar: bar["trade_time"])
        ratios[code] = compute_above_average_price_ratio(today)
        if not today:
            failed.append(code)
    if failed:
        print(f"  ⚠️  {len(failed)} 只拉不到当日分钟线, 已按「均价线规则不通过」剔除: "
              f"{', '.join(failed)}")
    result = selected.copy()
    result["above_average_price_ratio"] = result["ts_code"].map(ratios)
    return result


def _today_string() -> str:
    return time.strftime("%Y-%m-%d")


def save_signals(selected: pd.DataFrame) -> Path:
    """名单落盘留档 (data/cache/late_session_signals/YYYYMMDD.json)"""
    import json

    out_dir = Path("data/cache/late_session_signals")
    out_dir.mkdir(parents=True, exist_ok=True)
    out_path = out_dir / f"{time.strftime('%Y%m%d')}.json"
    payload = {
        "signal_date": time.strftime("%Y-%m-%d"),
        "signals": [
            {"ts_code": row["ts_code"], "name": row["name"],
             "entry_price": float(row["price"])}
            for _, row in selected.iterrows()
        ],
    }
    out_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    return out_path


def main() -> int:
    parser = argparse.ArgumentParser(description="尾盘选股实盘扫描 (先本地过滤再发请求)")
    parser.add_argument("--save-signals", action="store_true",
                        help="名单落盘留档 (data/cache/late_session_signals/YYYYMMDD.json)")
    parser.add_argument("--min-above-average-ratio", type=float,
                        default=SCREEN_RULES["均价线上方时间占比下限"],
                        help="「在均价线上方的时间占比」下限 (默认0.85)。"
                             "⚠️ 逐根严格判定会把候选全筛空, 实测 12 只候选占比 0.56~0.92")
    args = parser.parse_args()

    print("=== 尾盘选股扫描 (实盘) ===")
    stock_basic = DataStore.load_stock_basic()
    daily = DataStore.load_all_daily_full(years=0.6)
    print(f"  本地: stock_basic {len(stock_basic)} 只 | 日线 {len(daily)} 行 "
          f"({daily['trade_date'].min()} ~ {daily['trade_date'].max()})")

    started = time.time()
    prefilter = build_prefilter(daily, stock_basic)
    print(f"  Step 0 本地预筛 → {len(prefilter)} 只 (主板非ST + 市值区间 + 近{RECENT_LIMIT_UP_DAYS}日涨停)")
    if prefilter.empty:
        print("  预筛后无票, 结束")
        return 0

    symbols = [to_sina_symbol(code) for code in prefilter["ts_code"]]
    snapshots = fetch_snapshots(symbols, batch_size=SNAPSHOT_BATCH_SIZE)
    print(f"  Step 1 快照 {len(snapshots)}/{len(symbols)} 只 "
          f"({-(-len(symbols) // SNAPSHOT_BATCH_SIZE)} 个请求, {time.time() - started:.1f}s)")

    standard = _snapshot_to_standard_frame(snapshots, prefilter)
    evaluated = evaluate_rules(standard)
    selected = screen_candidates(standard)
    print(f"  Step 2 全部条件通过 → {len(selected)} 只")

    if not selected.empty:
        verified = verify_above_average_price(selected)
        threshold = args.min_above_average_ratio
        verified["通过均价线规则"] = verified["above_average_price_ratio"] >= threshold
        selected = verified[verified["通过均价线规则"]].copy()
        columns = ["ts_code", "name", "price", "change_pct", "volume_ratio", "turnover_rate",
                   "total_market_value_yi", "recent_limit_up_pct", "price_to_average",
                   "above_average_price_ratio", "通过均价线规则"]
        print()
        print(verified[columns].round(3).to_string(index=False))
        print(f"\n  → 候选 (过 8 条规则) {len(verified)} 只: {', '.join(verified['ts_code'])}")
        print(f"  → 均价线上方占比 ≥{threshold:.0%} 通过 {len(selected)} 只: "
              f"{', '.join(selected['ts_code']) if not selected.empty else '无'}")
        if args.save_signals and not selected.empty:
            saved = save_signals(selected)
            print(f"  💾 名单已落盘: {saved}")

    return 0


if __name__ == "__main__":
    sys.exit(main())

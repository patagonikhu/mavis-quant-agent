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
    Step 3  (可选) 盯回踩: 价格贴到当日均价且不破 → 触发下单提示

用法:
    bash tools/with_venv.sh python -m tools.storage.late_session_scan
    bash tools/with_venv.sh python -m tools.storage.late_session_scan --watch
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
    screen_candidates,
)
from tools.storage.sources.sina import fetch_minute_bars, fetch_snapshots, to_sina_symbol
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


def watch_average_price_touch(selected: pd.DataFrame, poll_seconds: int = 30,
                              touch_ratio: float = 1.002) -> None:
    """盯入选票回踩当日均价线 (价贴住均价且不破 → 触发)"""
    if selected.empty:
        print("  名单为空, 无需盯盘")
        return
    symbols = {code: to_sina_symbol(code) for code in selected["ts_code"]}
    print(f"\n👀 盯回踩均价线 (每 {poll_seconds}s 一轮, 贴住阈值 {touch_ratio}) — Ctrl+C 退出")
    while True:
        snapshots = fetch_snapshots(list(symbols.values()))
        for snapshot in snapshots:
            code = snapshot["sina_symbol"][2:] + (".SH" if snapshot["sina_symbol"].startswith("sh") else ".SZ")
            average_price = snapshot["traded_amount_yuan"] / snapshot["traded_volume_share"]
            ratio = snapshot["price"] / average_price
            if 1.0 <= ratio <= touch_ratio:
                print(f"  🔔 {code} {snapshot['name']} 现价 {snapshot['price']} 均价 {average_price:.2f} "
                      f"比值 {ratio:.4f} ← 回踩不破, 可下单")
        time.sleep(poll_seconds)


def compute_above_average_price_ratio(bars_today: list[dict]) -> float:
    """「在均价线上方的时间占比」: 收盘价高于当时累计均价的 K 线占比

    ⚠️ 不是「一根都不能跌破」—— 日内短暂跌破均价线是常态 (实测 48 根里常跌 3~5 根),
       严格逐根判定会把候选全筛空。占比口径才对应「全天基本都在均价线上方」。

    Args:
        bars_today: 当日 5 分钟 K 线 (按时间升序)

    Returns:
        0.0 ~ 1.0; 无有效 bar 时返回 1.0 (视为通过, 由调用方决定)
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
        return 1.0
    return above / total


def verify_above_average_price(selected: pd.DataFrame) -> pd.DataFrame:
    """对候选票拉当日 5 分钟 K 线, 算「在均价线上方的时间占比」

    ⚠️ 分钟线只对**候选**拉 (通常 0~12 只) —— 全市场拉不现实 (5min 只回溯 42 个交易日)。
    """
    if selected.empty:
        return selected
    ratios: dict[str, float] = {}
    for code in selected["ts_code"]:
        symbol = to_sina_symbol(code)
        bars = fetch_minute_bars(symbol, scale=5, datalen=200)
        today = sorted((bar for bar in bars if bar["trade_time"][:10] == _today_string()),
                       key=lambda bar: bar["trade_time"])
        ratios[code] = compute_above_average_price_ratio(today)
    result = selected.copy()
    result["above_average_price_ratio"] = result["ts_code"].map(ratios)
    return result


def _today_string() -> str:
    return time.strftime("%Y-%m-%d")


def save_signals(selected: pd.DataFrame) -> Path:
    """名单落盘 (给次日卖出盯盘用)"""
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


def load_latest_signals() -> tuple[Path, list[dict]]:
    """读最近一次落盘的名单"""
    import json

    out_dir = Path("data/cache/late_session_signals")
    files = sorted(out_dir.glob("*.json"))
    if not files:
        return Path(""), []
    latest = files[-1]
    payload = json.loads(latest.read_text(encoding="utf-8"))
    return latest, payload.get("signals", [])


def watch_next_day_exit(sell_target_pct: float, stop_loss_pct: float,
                        poll_seconds: int = 15) -> None:
    """次日早盘盯盘: 冲高到目标 → 提示卖出; 跌破止损 → 提示离场

    ⚠️ 只给**提示**, 不下单 (项目没有券商接口)。
    """
    signal_path, signals = load_latest_signals()
    if not signals:
        print("  找不到已落盘的信号 (data/cache/late_session_signals/*.json)")
        return
    symbols = {item["ts_code"]: to_sina_symbol(item["ts_code"]) for item in signals}
    entry_prices = {item["ts_code"]: item["entry_price"] for item in signals}
    print(f"\n💰 次日卖出盯盘 (信号来自 {signal_path.name}, {len(signals)} 只)")
    print(f"   冲高 +{sell_target_pct}% → 卖出提示 | 跌破 -{stop_loss_pct}% → 离场提示 | "
          f"每 {poll_seconds}s 一轮 — Ctrl+C 退出")
    alerted: set[str] = set()
    while True:
        snapshots = fetch_snapshots(list(symbols.values()))
        for snapshot in snapshots:
            code = snapshot["sina_symbol"][2:] + (".SH" if snapshot["sina_symbol"].startswith("sh") else ".SZ")
            entry_price = entry_prices.get(code)
            if not entry_price:
                continue
            change_pct = (snapshot["price"] / entry_price - 1) * 100
            limit_down_price = round(snapshot["previous_close"] * 0.9, 2)
            if snapshot["price"] <= limit_down_price + 0.001:
                print(f"  ⚠️  {code} {snapshot['name']} 跌停 {snapshot['price']} — **卖不出去**, 排队等开板")
                alerted.add(code)
            elif change_pct >= sell_target_pct and code not in alerted:
                print(f"  🔔 {code} {snapshot['name']} 现价 {snapshot['price']} (进场 {entry_price:.2f}, "
                      f"{change_pct:+.2f}%) → **冲高达标, 卖出**")
                alerted.add(code)
            elif change_pct <= -stop_loss_pct and code not in alerted:
                print(f"  🛑 {code} {snapshot['name']} 现价 {snapshot['price']} (进场 {entry_price:.2f}, "
                      f"{change_pct:+.2f}%) → **跌破止损, 离场**")
                alerted.add(code)
        time.sleep(poll_seconds)


def main() -> int:
    parser = argparse.ArgumentParser(description="尾盘选股实盘扫描 (先本地过滤再发请求)")
    parser.add_argument("--watch", action="store_true", help="出名单后继续盯回踩均价线")
    parser.add_argument("--exit-watch", action="store_true",
                        help="次日卖出盯盘模式 (读已落盘名单, 冲高提示卖出)")
    parser.add_argument("--sell-target", type=float, default=2.0, help="卖出目标涨幅%% (默认2)")
    parser.add_argument("--stop-loss", type=float, default=1.0, help="卖出模式止损%% (默认1)")
    parser.add_argument("--poll-seconds", type=int, default=30, help="盯盘轮询间隔秒 (默认30)")
    parser.add_argument("--touch-ratio", type=float, default=1.002,
                        help="贴住均价的比值上限 (默认1.002, 即贴住均价线)")
    parser.add_argument("--save-signals", action="store_true", help="名单落盘 (供次日卖出盯盘)")
    parser.add_argument("--min-above-average-ratio", type=float,
                        default=SCREEN_RULES["均价线上方时间占比下限"],
                        help="「在均价线上方的时间占比」下限 (默认0.85)。"
                             "⚠️ 逐根严格判定会把候选全筛空, 实测 12 只候选占比 0.56~0.92")
    args = parser.parse_args()

    if args.exit_watch:
        print("=== 尾盘选股 · 次日卖出盯盘 ===")
        watch_next_day_exit(args.sell_target, args.stop_loss,
                             poll_seconds=max(5, args.poll_seconds // 2))
        return 0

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
        print(f"\n  → 在均价线上方时间占比 ≥{threshold:.0%} 的: {len(selected)} 只 "
              f"({', '.join(selected['ts_code']) if not selected.empty else '无'})")
        if args.save_signals and not selected.empty:
            saved = save_signals(selected)
            print(f"  💾 名单已落盘: {saved}")

    if args.watch:
        watch_average_price_touch(selected, poll_seconds=args.poll_seconds,
                                  touch_ratio=args.touch_ratio)
    return 0


if __name__ == "__main__":
    sys.exit(main())

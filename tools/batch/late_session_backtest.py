#!/usr/bin/env python
"""
late_session_backtest.py — 尾盘选股「历史回测」(0 网络, 走 DataStore)

业务: 沪深主板尾盘进场 (信号日收盘) → 次日冲高离场, 回测这套规则的胜率与均收益。

⚠️ 筛选规则**不在这里实现** —— 与实盘共用 tools/analysis/late_session_screener.py,
   保证「回测口径 = 实盘口径」。

交易模拟走 tools/analysis/trade_simulator.py 的双边模拟 (项目铁律: 不许自己另算):
    入场 = 信号日收盘 (ENTRY_SIGNAL_CLOSE)
    止盈 = 次日盘中最高价触及 +N% → 止盈成交
    止损 = 次日盘中最低价触及 -N% → 止损成交
    到期 = 次日收盘平仓 (holding_days=1)

用法:
    bash tools/with_venv.sh python -m tools.batch.late_session_backtest
    bash tools/with_venv.sh python -m tools.batch.late_session_backtest --years 3 --take-profit 3 --stop-loss 1.5
"""
from __future__ import annotations

import argparse
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

import pandas as pd

from tools.analysis.late_session_screener import SCREEN_RULES, screen_candidates
from tools.analysis.trade_simulator import (
    ENTRY_SIGNAL_CLOSE,
    simulate_trade,
    summarize_trades,
)
from tools.storage.store import DataStore

RECENT_LIMIT_UP_DAYS = 20       # 近 20 个交易日有过涨停
AVERAGE_VOLUME_DAYS = 5         # 量比分母: 前 5 个交易日均量


def prepare_history(daily: pd.DataFrame) -> pd.DataFrame:
    """加两列派生指标: 近 20 日最大涨幅 / 前 5 日均量 (与实盘同口径)"""
    df = daily.sort_values(["ts_code", "trade_date"]).reset_index(drop=True)
    shifted_change = df.groupby("ts_code", sort=False)["pct_chg"].shift(1)
    df["recent_limit_up_pct"] = (
        shifted_change.groupby(df["ts_code"], sort=False)
        .rolling(RECENT_LIMIT_UP_DAYS, min_periods=1).max()
        .reset_index(level=0, drop=True)
    )
    shifted_volume = df.groupby("ts_code", sort=False)["vol"].shift(1)
    df["average_volume_lot"] = (
        shifted_volume.groupby(df["ts_code"], sort=False)
        .rolling(AVERAGE_VOLUME_DAYS, min_periods=1).mean()
        .reset_index(level=0, drop=True)
    )
    return df


def build_standard_frame(day_rows: pd.DataFrame, stock_basic: pd.DataFrame) -> pd.DataFrame:
    """把某个交易日的日线行转成筛选器的标准输入 (与实盘同一套算法)"""
    frame = day_rows.merge(
        stock_basic[["ts_code", "name", "total_share", "float_share"]],
        on="ts_code", how="inner")
    frame = frame[frame["total_share"].gt(0) & frame["float_share"].gt(0)]

    frame["price"] = frame["close"]
    frame["previous_close"] = frame["pre_close"]
    frame["traded_volume_share"] = frame["vol"] * 100          # 日线 vol 单位=手 → 股
    frame["traded_amount_yuan"] = frame["amount"] * 1000      # 日线 amount 单位=千元 → 元
    frame["volume_ratio"] = frame["traded_volume_share"] / (frame["average_volume_lot"] * 100)
    frame["turnover_rate"] = frame["traded_volume_share"] / (frame["float_share"] * 1e4) * 100
    frame["total_market_value_yi"] = frame["total_share"] * frame["price"] / 1e4

    return frame[[
        "ts_code", "name", "price", "previous_close",
        "traded_volume_share", "traded_amount_yuan",
        "volume_ratio", "turnover_rate", "total_market_value_yi", "recent_limit_up_pct",
    ]]


def collect_signals(history: pd.DataFrame, stock_basic: pd.DataFrame) -> pd.DataFrame:
    """逐日筛候选 → 信号表 (ts_code, signal_date, 次日开盘隔夜收益)"""
    rows: list[dict] = []
    for trade_date, day_rows in history.groupby("trade_date", sort=True):
        standard = build_standard_frame(day_rows, stock_basic)
        if standard.empty:
            continue
        selected = screen_candidates(standard)
        for _, row in selected.iterrows():
            rows.append({"ts_code": row["ts_code"], "signal_date": trade_date,
                         "entry_price": row["price"]})
    return pd.DataFrame(rows)


def run_backtest(history: pd.DataFrame, stock_basic: pd.DataFrame,
                 holding_days: int, take_profit_pct: float, stop_loss_pct: float,
                 entry_mode: str = ENTRY_SIGNAL_CLOSE) -> list[dict]:
    """信号 → 模拟交易 (双边模拟走 trade_simulator)"""
    signals = collect_signals(history, stock_basic)
    if signals.empty:
        return []

    involved = set(signals["ts_code"])
    klines: dict[str, list[dict]] = {}
    for code, group in history[history["ts_code"].isin(involved)].groupby("ts_code"):
        klines[code] = group[["trade_date", "open", "high", "low", "close"]].to_dict("records")

    trades: list[dict] = []
    for _, signal in signals.iterrows():
        code = signal["ts_code"]
        bars = klines.get(code)
        if not bars:
            continue
        signal_index = next((i for i, bar in enumerate(bars) if bar["trade_date"] == signal["signal_date"]), -1)
        if signal_index < 0:
            continue
        result = simulate_trade(
            bars, signal_index,
            holding_days=holding_days,
            take_profit_pct=take_profit_pct,
            stop_loss_pct=stop_loss_pct,
            entry_mode=entry_mode,
        )
        if result:
            result["ts_code"] = code
            result["signal_date"] = signal["signal_date"]
            trades.append(result)
    return trades


def overnight_gap_statistics(history: pd.DataFrame, signals: pd.DataFrame) -> dict:
    """诊断: 信号日收盘买 → 次日开盘卖 的隔夜跳空收益分布

    ⚠️ 这不是交易模拟 (主口径仍是 trade_simulator 双边模拟), 是**统计事实**:
       用来回答「隔夜到底有没有差价」。
    """
    if signals.empty:
        return {}
    involved = set(signals["ts_code"])
    subset = history[history["ts_code"].isin(involved)].sort_values(["ts_code", "trade_date"])
    rows = subset[["ts_code", "trade_date", "open", "close"]].to_dict("records")
    by_code: dict[str, list[dict]] = {}
    for row in rows:
        by_code.setdefault(row["ts_code"], []).append(row)

    gaps: list[float] = []
    for _, signal in signals.iterrows():
        bars = by_code.get(signal["ts_code"])
        if not bars:
            continue
        index = next((i for i, bar in enumerate(bars) if bar["trade_date"] == signal["signal_date"]), -1)
        if index < 0 or index + 1 >= len(bars):
            continue
        entry_price = float(bars[index]["close"])
        next_open = float(bars[index + 1]["open"])
        if entry_price > 0:
            gaps.append((next_open / entry_price - 1) * 100)
    if not gaps:
        return {}
    series = pd.Series(gaps)
    return {
        "样本数": len(gaps),
        "均收益%": round(series.mean(), 3),
        "中位%": round(series.median(), 3),
        "胜率%": round((series > 0).mean() * 100, 1),
        "最好%": round(series.max(), 3),
        "最差%": round(series.min(), 3),
        "低开超1%占比%": round((series < -1).mean() * 100, 1),
        "高开超1%占比%": round((series > 1).mean() * 100, 1),
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="尾盘选股历史回测 (0 网络)")
    parser.add_argument("--years", type=float, default=2.0, help="回看年数 (默认2)")
    parser.add_argument("--holding-days", type=int, default=2,
                        help="检查窗口根数 (默认2)。⚠️ 信号日收盘进场时, 当日 bar 已过不可检查, "
                             "所以传 2 才等于「只看次日一根 bar」; 传 1 会得到空窗口 (全 0 收益)")
    parser.add_argument("--take-profit", type=float, default=2.0, help="止盈百分比 (默认2)")
    parser.add_argument("--stop-loss", type=float, default=1.0, help="止损百分比 (默认1)")
    parser.add_argument("--write-md", action="store_true", help="写 docs/research/ 回测报告")
    parser.add_argument("--entry-mode", choices=["signal-close", "next-open"], default="signal-close",
                        help="进场口径: signal-close=信号日收盘 (尾盘进场) / next-open=信号次日开盘 (对照组)")
    args = parser.parse_args()

    print("=== 尾盘选股回测 ===")
    print(f"  规则: 涨幅 {SCREEN_RULES['涨幅下限_pct']}~{SCREEN_RULES['涨幅上限_pct']}% | "
          f"量比>{SCREEN_RULES['量比下限']} | 换手 {SCREEN_RULES['换手率下限_pct']}~{SCREEN_RULES['换手率上限_pct']}% | "
          f"市值 {SCREEN_RULES['总市值下限_亿']}~{SCREEN_RULES['总市值上限_亿']}亿 | "
          f"近{RECENT_LIMIT_UP_DAYS}日涨停")
    print(f"  交易: 信号日收盘进场 → 持有 {args.holding_days} 日 | 止盈 +{args.take_profit}% | 止损 -{args.stop_loss}%")

    started = time.time()
    daily = DataStore.load_all_daily_full(years=args.years)
    stock_basic = DataStore.load_stock_basic()
    print(f"  数据: 日线 {len(daily)} 行 ({daily['trade_date'].min()} ~ {daily['trade_date'].max()}), "
          f"stock_basic {len(stock_basic)} 只 ({time.time() - started:.1f}s)")

    history = prepare_history(daily)
    print(f"  派生指标算完 ({time.time() - started:.1f}s)")

    signals = collect_signals(history, stock_basic)
    print(f"  信号笔数: {len(signals)} ({time.time() - started:.1f}s)")

    gap_stats = overnight_gap_statistics(history, signals)
    if gap_stats:
        print("\n=== 诊断: 信号日收盘买 → 次日开盘卖 (隔夜跳空) ===")
        print(f"  样本 {gap_stats['样本数']} | 均 {gap_stats['均收益%']}% | 中位 {gap_stats['中位%']}% | "
              f"胜率 {gap_stats['胜率%']}%")
        print(f"  最好 {gap_stats['最好%']}% / 最差 {gap_stats['最差%']}% | "
              f"低开超1% 占 {gap_stats['低开超1%占比%']}% | 高开超1% 占 {gap_stats['高开超1%占比%']}%")

    print("\n=== 参数敏感性 (双边模拟) ===")
    parameter_sets = [
        (args.take_profit, args.stop_loss),
        (1.0, 1.0), (2.0, 2.0), (2.0, 99.0), (3.0, 1.5), (3.0, 2.0), (5.0, 3.0),
    ]
    seen: set[tuple[float, float]] = set()
    rows = []
    for take_profit, stop_loss in parameter_sets:
        if (take_profit, stop_loss) in seen:
            continue
        seen.add((take_profit, stop_loss))
        trades = run_backtest(history, stock_basic, args.holding_days, take_profit, stop_loss)
        summary = summarize_trades(trades)
        if not trades:
            continue
        rows.append((take_profit, stop_loss, summary))
    print(f"  {'止盈':>6} {'止损':>6} {'笔数':>6} {'胜率':>7} {'均收益':>8} {'中位':>7} "
          f"{'止盈率':>7} {'止损率':>7} {'到期率':>7}")
    for take_profit, stop_loss, summary in rows:
        stop_text = "无" if stop_loss >= 90 else f"{stop_loss}%"
        print(f"  {take_profit:>5.1f}% {stop_text:>6} {summary['total']:>6} "
              f"{summary['win_rate']:>6.1f}% {summary['avg_return']:>7.3f}% {summary['median_return']:>6.2f}% "
              f"{summary['take_profit_rate']:>6.1f}% {summary['stop_loss_rate']:>6.1f}% {summary['expired_rate']:>6.1f}%")

    trades = run_backtest(history, stock_basic, args.holding_days, args.take_profit, args.stop_loss,
                           ENTRY_SIGNAL_CLOSE if args.entry_mode == "signal-close" else ENTRY_NEXT_OPEN)
    summary = summarize_trades(trades)
    print(f"\n=== 主口径结果 (止盈 +{args.take_profit}% / 止损 -{args.stop_loss}%) "
          f"({time.time() - started:.1f}s) ===")
    if not trades:
        print("  无信号")
        return 1
    print(f"  信号笔数: {summary['total']}")
    print(f"  胜率: {summary['win_rate']}%  ({summary['win_count']} 胜)")
    print(f"  **均收益: {summary['avg_return']}%**  中位 {summary['median_return']}%  "
          f"最好 {summary['best_return']}% / 最差 {summary['worst_return']}%")
    print(f"  平均盈利 {summary['avg_win']}% / 平均亏损 {summary['avg_loss']}%")
    print(f"  止盈 {summary['take_profit_count']} 笔 ({summary['take_profit_rate']}%) | "
          f"止损 {summary['stop_loss_count']} 笔 ({summary['stop_loss_rate']}%) | "
          f"到期 {summary['expired_count']} 笔 ({summary['expired_rate']}%)")
    print(f"  平均持有 {summary['avg_holding_days']} 日 | 平均最大浮盈 {summary['avg_max_gain']}% | "
          f"平均最大回撤 {summary['avg_max_drawdown']}%")

    trades_frame = pd.DataFrame(trades)
    if args.write_md:
        out_dir = Path("docs/research")
        out_dir.mkdir(parents=True, exist_ok=True)
        out_path = out_dir / "late_session_backtest.md"
        lines = [
            "# 尾盘选股回测报告",
            "",
            f"> 回看 {args.years} 年 | 信号日收盘进场 | 持有 {args.holding_days} 日 | "
            f"止盈 +{args.take_profit}% | 止损 -{args.stop_loss}% | 数据日 {daily['trade_date'].max()}",
            "",
            "## 汇总",
            "",
            "| 指标 | 值 |",
            "|---|---|",
            f"| 信号笔数 | {summary['total']} |",
            f"| 胜率 | {summary['win_rate']}% |",
            f"| **均收益** | **{summary['avg_return']}%** |",
            f"| 中位收益 | {summary['median_return']}% |",
            f"| 最好 / 最差 | {summary['best_return']}% / {summary['worst_return']}% |",
            f"| 平均盈利 / 平均亏损 | {summary['avg_win']}% / {summary['avg_loss']}% |",
            f"| 止盈率 / 止损率 / 到期率 | {summary['take_profit_rate']}% / {summary['stop_loss_rate']}% / {summary['expired_rate']}% |",
            "",
            "## 逐笔明细",
            "",
            "| 信号日 | 代码 | 入场价 | 出场价 | 收益 | 离场原因 |",
            "|---|---|---|---|---|---|",
        ]
        for trade in sorted(trades, key=lambda x: x["signal_date"]):
            lines.append(
                f"| {trade['signal_date']} | {trade['ts_code']} | {trade.get('entry_price', 0):.2f} | "
                f"{trade.get('exit_price', 0):.2f} | {trade['return_pct']:+.2f}% | {trade['exit_reason']} |"
            )
        out_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
        print(f"\n  → {out_path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())

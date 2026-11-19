"""
test_trade_simulator.py — 回测交易模拟 (止盈/止损双边) 单元测试

口径来源: tools/analysis/trade_simulator.py
  - 止盈: 入场后 N 个交易日内, 盘中最高价触及 +target% → 止盈成交
  - 止损: 入场后 N 个交易日内, 盘中最低价触及 -stop% → 止损成交
  - 到期: 都没触及 → 第 N 个交易日收盘价平仓
  - 同日双触 → 保守按止损
  - 胜率 = 实际盈亏 > 0

跑: bash tools/with_venv.sh python -m pytest tests/unit/test_trade_simulator.py -q
"""
import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))

from tools.analysis.trade_simulator import (
    DEFAULT_STOP_LOSS_PCT,
    DEFAULT_TAKE_PROFIT_PCT,
    ENTRY_NEXT_OPEN,
    ENTRY_SIGNAL_CLOSE,
    EXIT_EXPIRED,
    EXIT_STOP_LOSS,
    EXIT_TAKE_PROFIT,
    simulate_trade,
    summarize_trades,
)


def _bar(date, open_, high, low, close):
    return {"trade_date": date, "open": open_, "high": high, "low": low, "close": close}


def _flat_kline(count, price=10.0):
    """count 根不涨不跌的 K线 (日期递增)"""
    return [_bar(f"2026010{i}", price, price, price, price) for i in range(1, count + 1)]


def test_defaults_pinned():
    assert DEFAULT_TAKE_PROFIT_PCT == 5.0
    assert DEFAULT_STOP_LOSS_PCT == 3.0


def test_take_profit_hit():
    kline = _flat_kline(6)
    kline[1] = _bar("20260102", 10.0, 10.6, 9.9, 10.5)
    trade = simulate_trade(kline, signal_index=0, holding_days=5)
    assert trade["exit_reason"] == EXIT_TAKE_PROFIT
    assert trade["exit_price"] == pytest.approx(10.5)
    assert trade["return_pct"] == pytest.approx(5.0)
    assert trade["holding_days"] == 1


def test_stop_loss_hit():
    kline = _flat_kline(6)
    kline[2] = _bar("20260103", 10.0, 10.1, 9.6, 9.8)
    trade = simulate_trade(kline, signal_index=0, holding_days=5)
    assert trade["exit_reason"] == EXIT_STOP_LOSS
    assert trade["exit_price"] == pytest.approx(9.7)
    assert trade["return_pct"] == pytest.approx(-3.0)
    assert trade["holding_days"] == 2


def test_expired_at_window_close():
    kline = _flat_kline(6)
    kline[5] = _bar("20260106", 10.0, 10.2, 9.9, 10.1)
    trade = simulate_trade(kline, signal_index=0, holding_days=5)
    assert trade["exit_reason"] == EXIT_EXPIRED
    assert trade["exit_price"] == pytest.approx(10.1)
    assert trade["return_pct"] == pytest.approx(1.0)
    assert trade["holding_days"] == 5


def test_same_day_double_touch_is_stop_loss_first():
    """同日既触及止盈又触及止损 → 保守按止损 (盘中先后不可知)"""
    kline = _flat_kline(6)
    kline[1] = _bar("20260102", 10.0, 10.6, 9.6, 10.0)
    trade = simulate_trade(kline, signal_index=0, holding_days=5)
    assert trade["exit_reason"] == EXIT_STOP_LOSS
    assert trade["return_pct"] == pytest.approx(-3.0)


def test_exact_boundary_triggers():
    """恰好 +5.0% / -3.0% 也算触及"""
    kline = _flat_kline(6)
    kline[1] = _bar("20260102", 10.0, 10.5, 10.0, 10.4)
    trade = simulate_trade(kline, signal_index=0, holding_days=5)
    assert trade["exit_reason"] == EXIT_TAKE_PROFIT

    kline2 = _flat_kline(6)
    kline2[1] = _bar("20260102", 10.0, 10.0, 9.7, 9.8)
    trade2 = simulate_trade(kline2, signal_index=0, holding_days=5)
    assert trade2["exit_reason"] == EXIT_STOP_LOSS


def test_window_too_short_returns_none():
    kline = _flat_kline(3)
    assert simulate_trade(kline, signal_index=0, holding_days=5) is None


def test_next_open_entry_uses_next_day_open():
    kline = _flat_kline(6)
    kline[1] = _bar("20260102", 10.2, 10.3, 10.1, 10.25)
    trade = simulate_trade(kline, signal_index=0, holding_days=5, entry_mode=ENTRY_NEXT_OPEN)
    assert trade["entry_price"] == pytest.approx(10.2)
    assert trade["entry_date"] == "20260102"


def test_signal_close_entry_ignores_signal_day_intraday():
    """信号当日收盘才出信号 → 当日盘中最高价不能用于止盈判定"""
    kline = _flat_kline(6)
    kline[0] = _bar("20260101", 10.0, 12.0, 10.0, 10.0)   # 当日冲到 +20%
    trade = simulate_trade(kline, signal_index=0, holding_days=5, entry_mode=ENTRY_SIGNAL_CLOSE)
    assert trade["entry_price"] == pytest.approx(10.0)
    assert trade["exit_reason"] == EXIT_EXPIRED


def test_entry_day_intraday_can_trigger_take_profit():
    """次日开盘入场 → 当天盘中即可止盈"""
    kline = _flat_kline(6)
    kline[1] = _bar("20260102", 10.0, 10.7, 9.9, 10.6)
    trade = simulate_trade(kline, signal_index=0, holding_days=5, entry_mode=ENTRY_NEXT_OPEN)
    assert trade["exit_reason"] == EXIT_TAKE_PROFIT
    assert trade["holding_days"] == 1


def test_max_gain_and_drawdown_tracked():
    kline = _flat_kline(8)
    kline[1] = _bar("20260102", 10.0, 10.9, 9.0, 10.0)   # 盘中浮盈 +9% / 浮亏 -10%
    trade = simulate_trade(kline, signal_index=0, holding_days=6)
    assert trade["max_gain_pct"] == pytest.approx(9.0)
    assert trade["max_drawdown_pct"] == pytest.approx(-10.0)


def test_summarize_trades_counts_exit_reasons():
    trades = [
        {"return_pct": 5.0, "exit_reason": EXIT_TAKE_PROFIT, "holding_days": 2,
         "max_gain_pct": 6.0, "max_drawdown_pct": -1.0},
        {"return_pct": -3.0, "exit_reason": EXIT_STOP_LOSS, "holding_days": 3,
         "max_gain_pct": 1.0, "max_drawdown_pct": -4.0},
        {"return_pct": 1.0, "exit_reason": EXIT_EXPIRED, "holding_days": 20,
         "max_gain_pct": 3.0, "max_drawdown_pct": -2.0},
        {"return_pct": -1.0, "exit_reason": EXIT_EXPIRED, "holding_days": 20,
         "max_gain_pct": 2.0, "max_drawdown_pct": -3.0},
    ]
    s = summarize_trades(trades)
    assert s["total"] == 4
    assert s["win_rate"] == 50.0          # 实际盈亏 > 0 的比例
    assert s["win_count"] == 2
    assert s["take_profit_count"] == 1
    assert s["stop_loss_count"] == 1
    assert s["expired_count"] == 2
    assert s["take_profit_rate"] == 25.0
    assert s["stop_loss_rate"] == 25.0
    assert s["expired_rate"] == 50.0
    assert s["avg_return"] == pytest.approx(0.5)
    assert s["median_return"] == pytest.approx(1.0)
    assert s["best_return"] == pytest.approx(5.0)
    assert s["worst_return"] == pytest.approx(-3.0)
    assert s["avg_win"] == pytest.approx(3.0)
    assert s["avg_loss"] == pytest.approx(-2.0)


def test_summarize_empty():
    assert summarize_trades([]) == {"total": 0}

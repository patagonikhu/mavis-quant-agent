"""
test_trailing_stop.py — 移动止损单元测试

口径 (tools/analysis/trade_simulator.py):
  - 浮盈峰值达 +激活% 后进入保护模式
  - 保护价 = 入场价 × (1 + 峰值浮盈 × 回撤比例), 跌破 → 移动止损成交
  - 保护价基于**前一日收盘时**的峰值 (实盘只能挂前一天的价, 当天路径未知)

跑: bash tools/with_venv.sh python -m pytest tests/unit/test_trailing_stop.py -q
"""
import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))

from tools.analysis.trade_simulator import (
    EXIT_EXPIRED,
    EXIT_STOP_LOSS,
    EXIT_TAKE_PROFIT,
    EXIT_TRAILING_STOP,
    simulate_trade,
    summarize_trades,
)


def _bar(date, open_, high, low, close):
    return {"trade_date": date, "open": open_, "high": high, "low": low, "close": close}


def _flat_kline(count, price=10.0):
    return [_bar(f"2026010{i}", price, price, price, price) for i in range(1, count + 1)]


def test_trailing_disabled_matches_fixed_stop_behaviour():
    """trailing_activation_pct=0 → 行为与纯固定止损完全一致 (向后兼容)"""
    kline = _flat_kline(8)
    kline[1] = _bar("20260102", 10.0, 10.9, 9.0, 10.0)   # 大振幅: 浮盈 +9% 但先跌破 -3%
    trade = simulate_trade(kline, signal_index=0, holding_days=6,
                           trailing_activation_pct=0.0)
    assert trade["exit_reason"] == EXIT_STOP_LOSS
    assert trade["return_pct"] == pytest.approx(-3.0)


def test_trailing_triggers_after_drawdown():
    """峰值浮盈 +4% → 保护价 = 入场价 × 1.02 (回撤一半); 跌破 → 移动止损"""
    kline = _flat_kline(8)
    # 第1天: 冲到 +4% (high 10.4), 收盘回到 10.0
    kline[1] = _bar("20260102", 10.0, 10.4, 9.95, 10.0)
    # 第2天: 最低 10.15 > 保护价 10.2? 不, 10.15 < 10.2 → 触发移动止损
    kline[2] = _bar("20260103", 10.1, 10.15, 10.05, 10.1)
    trade = simulate_trade(kline, signal_index=0, holding_days=6,
                           trailing_activation_pct=3.0, trailing_drawdown_ratio=0.5)
    assert trade["exit_reason"] == EXIT_TRAILING_STOP
    # 峰值 +4% → 保护价 = 10 × (1 + 4×0.5/100) = 10.2 → 收益 +2%
    assert trade["exit_price"] == pytest.approx(10.2)
    assert trade["return_pct"] == pytest.approx(2.0)


def test_trailing_not_activated_below_threshold():
    """浮盈峰值没达激活阈值 → 不进保护模式, 仍走固定止损"""
    kline = _flat_kline(8)
    kline[1] = _bar("20260102", 10.0, 10.2, 9.95, 10.0)   # 只到 +2%
    kline[2] = _bar("20260103", 10.0, 10.05, 9.6, 9.8)     # 跌破 -3%
    trade = simulate_trade(kline, signal_index=0, holding_days=6,
                           trailing_activation_pct=3.0, trailing_drawdown_ratio=0.5)
    assert trade["exit_reason"] == EXIT_STOP_LOSS
    assert trade["return_pct"] == pytest.approx(-3.0)


def test_trailing_guard_uses_previous_day_peak():
    """保护价基于**前一日**峰值 —— 当天创新高不能当天就抬高保护线 (实盘挂不了单)"""
    kline = _flat_kline(8)
    # 第1天: 只到 +1% (未激活)
    kline[1] = _bar("20260102", 10.0, 10.1, 9.95, 10.0)
    # 第2天: 冲到 +3.5% (high 10.35, 未到 +5% 止盈线), 最低 10.0 (未破 -3% 固定止损)
    #   → 若用「当日峰值」算保护价 (10×1.0175=10.175), 当天 low 10.0 就会被误杀
    #   → 用「前一日峰值」(+1%, 未达激活 3%) → 不保护, 当天不卖
    kline[2] = _bar("20260103", 10.0, 10.35, 10.0, 10.3)
    # 第3天: 前一日峰值 +3.5% → 保护价 = 10×(1+3.5×0.5/100) = 10.175; 当天 low 10.15 → 触发
    kline[3] = _bar("20260104", 10.3, 10.32, 10.15, 10.2)
    trade = simulate_trade(kline, signal_index=0, holding_days=6,
                           trailing_activation_pct=3.0, trailing_drawdown_ratio=0.5)
    assert trade["exit_reason"] == EXIT_TRAILING_STOP
    assert trade["return_pct"] == pytest.approx(1.75)


def test_take_profit_still_wins_when_both_hit():
    """止盈 +5% 先达到 → 止盈成交 (同日双触才按止损, 这里止损线没碰到)"""
    kline = _flat_kline(8)
    kline[1] = _bar("20260102", 10.0, 10.6, 9.95, 10.5)
    trade = simulate_trade(kline, signal_index=0, holding_days=6,
                           trailing_activation_pct=3.0, trailing_drawdown_ratio=0.5)
    assert trade["exit_reason"] == EXIT_TAKE_PROFIT
    assert trade["return_pct"] == pytest.approx(5.0)


def test_trailing_never_loses_more_than_fixed_stop():
    """移动止损离场价一定 ≥ 固定止损价 (保护价只会更高)"""
    kline = _flat_kline(8)
    kline[1] = _bar("20260102", 10.0, 10.6, 9.95, 10.0)
    kline[2] = _bar("20260103", 10.0, 10.1, 9.5, 9.6)
    trade = simulate_trade(kline, signal_index=0, holding_days=6,
                           trailing_activation_pct=3.0, trailing_drawdown_ratio=0.5)
    assert trade["return_pct"] >= -3.0


def test_expired_when_trailing_never_triggers():
    kline = _flat_kline(8)
    trade = simulate_trade(kline, signal_index=0, holding_days=6,
                           trailing_activation_pct=3.0, trailing_drawdown_ratio=0.5)
    assert trade["exit_reason"] == EXIT_EXPIRED


def test_summarize_counts_trailing_stop():
    trades = [
        {"return_pct": 5.0, "exit_reason": EXIT_TAKE_PROFIT, "holding_days": 2,
         "max_gain_pct": 6.0, "max_drawdown_pct": -1.0},
        {"return_pct": 2.0, "exit_reason": EXIT_TRAILING_STOP, "holding_days": 4,
         "max_gain_pct": 4.0, "max_drawdown_pct": -1.0},
        {"return_pct": -3.0, "exit_reason": EXIT_STOP_LOSS, "holding_days": 3,
         "max_gain_pct": 1.0, "max_drawdown_pct": -4.0},
    ]
    s = summarize_trades(trades)
    assert s["trailing_stop_count"] == 1
    assert s["trailing_stop_rate"] == pytest.approx(33.3)
    assert s["total"] == 3
    assert s["win_rate"] == pytest.approx(66.7)

"""
test_partial_take_profit.py — 分批止盈单元测试

口径 (tools/analysis/trade_simulator.py):
  - 浮盈达 +分批止盈% → 卖出 指定比例 落袋
  - 剩余仓位止损价上移到**成本价** (保本) → 再跌也不亏
  - 总收益 = 落袋部分 (按比例加权) + 剩余仓位收益 × (1 - 卖出比例)

跑: bash tools/with_venv.sh python -m pytest tests/unit/test_partial_take_profit.py -q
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


def test_partial_disabled_is_unchanged():
    """未启用分批 → 行为与原口径一致 (向后兼容)"""
    kline = _flat_kline(8)
    kline[1] = _bar("20260102", 10.0, 10.6, 9.95, 10.5)
    trade = simulate_trade(kline, signal_index=0, holding_days=6,
                           partial_take_profit_pct=0.0)
    assert trade["exit_reason"] == EXIT_TAKE_PROFIT
    assert trade["return_pct"] == pytest.approx(5.0)
    assert trade["partial_ratio"] == 0.0


def test_partial_sells_half_at_two_percent():
    """浮盈 +2% 卖一半 → 落袋 +1% (0.5 × 2%); 剩余仓位继续持有"""
    kline = _flat_kline(8)
    # 第1天: 冲到 +2.5% (high 10.25), 未到 +5% 总止盈
    kline[1] = _bar("20260102", 10.0, 10.25, 9.95, 10.1)
    # 第2天: 横盘 → 到期平仓
    trade = simulate_trade(kline, signal_index=0, holding_days=6,
                           partial_take_profit_pct=2.0, partial_take_profit_ratio=0.5)
    assert trade["partial_ratio"] == 0.5
    assert trade["realized_return_pct"] == pytest.approx(1.0)      # 0.5 × 2%
    assert trade["remaining_return_pct"] == pytest.approx(0.0)    # 剩余 0.5 份, 平价
    assert trade["return_pct"] == pytest.approx(1.0)


def test_partial_moves_remaining_stop_to_cost():
    """分批后剩余仓位止损移到**成本价** → 跌回成本就保本离场, 不再亏 -3%"""
    kline = _flat_kline(8)
    kline[1] = _bar("20260102", 10.0, 10.25, 9.95, 10.1)   # +2.5% → 卖一半
    kline[2] = _bar("20260103", 10.0, 10.05, 9.6, 9.7)     # 跌到 9.6 (破成本价)
    trade = simulate_trade(kline, signal_index=0, holding_days=6,
                           partial_take_profit_pct=2.0, partial_take_profit_ratio=0.5)
    # 剩余 0.5 份按成本价 10.0 卖 → 剩余收益 0; 整体 = 1.0 + 0 = +1%
    assert trade["exit_reason"] == EXIT_STOP_LOSS
    assert trade["exit_price"] == pytest.approx(10.0)      # 保本, 不是 9.7
    assert trade["return_pct"] == pytest.approx(1.0)
    assert trade["return_pct"] > -3.0                     # 比纯止损好


def test_partial_then_total_take_profit():
    """分批卖一半后, 剩余继续涨到 +5% → 总止盈; 总收益 = 1% + 0.5×5% = 3.5%"""
    kline = _flat_kline(8)
    kline[1] = _bar("20260102", 10.0, 10.25, 9.95, 10.1)   # +2.5% → 卖一半
    kline[2] = _bar("20260103", 10.1, 10.6, 10.05, 10.5)   # 涨到 +5% → 剩余全卖
    trade = simulate_trade(kline, signal_index=0, holding_days=6,
                           partial_take_profit_pct=2.0, partial_take_profit_ratio=0.5)
    assert trade["exit_reason"] == EXIT_TAKE_PROFIT
    assert trade["realized_return_pct"] == pytest.approx(1.0)
    assert trade["remaining_return_pct"] == pytest.approx(2.5)   # 0.5 × 5%
    assert trade["return_pct"] == pytest.approx(3.5)


def test_partial_plus_trailing_stop():
    """分批 + 移动止损组合: 分批落袋后, 剩余用浮盈回撤保护"""
    kline = _flat_kline(8)
    kline[1] = _bar("20260102", 10.0, 10.25, 9.95, 10.1)   # +2.5% → 卖一半
    kline[2] = _bar("20260103", 10.1, 10.4, 10.05, 10.3)   # 前日峰值 2.5% → 保护价 10×1.0125=10.125
    kline[3] = _bar("20260104", 10.2, 10.2, 10.05, 10.1)   # low 10.05 < 10.125 → 移动止损
    trade = simulate_trade(kline, signal_index=0, holding_days=6,
                           trailing_activation_pct=2.0, trailing_drawdown_ratio=0.5,
                           partial_take_profit_pct=2.0, partial_take_profit_ratio=0.5)
    assert trade["exit_reason"] == EXIT_TRAILING_STOP
    assert trade["realized_return_pct"] == pytest.approx(1.0)
    assert trade["return_pct"] > 1.0


def test_total_take_profit_wins_over_partial_same_day():
    """同一天既到 +2% 又到 +5% → 按总止盈 +5% 全卖 (比分批更优)"""
    kline = _flat_kline(8)
    kline[1] = _bar("20260102", 10.0, 10.6, 9.95, 10.5)
    trade = simulate_trade(kline, signal_index=0, holding_days=6,
                           partial_take_profit_pct=2.0, partial_take_profit_ratio=0.5)
    assert trade["exit_reason"] == EXIT_TAKE_PROFIT
    assert trade["partial_ratio"] == 0.0     # 没分批, 直接全卖
    assert trade["return_pct"] == pytest.approx(5.0)


def test_stop_loss_same_day_beats_partial():
    """同一天既破 -3% 又到 +2% → 保守按止损 (不触发分批)"""
    kline = _flat_kline(8)
    kline[1] = _bar("20260102", 10.0, 10.25, 9.6, 9.7)
    trade = simulate_trade(kline, signal_index=0, holding_days=6,
                           partial_take_profit_pct=2.0, partial_take_profit_ratio=0.5)
    assert trade["exit_reason"] == EXIT_STOP_LOSS
    assert trade["partial_ratio"] == 0.0
    assert trade["return_pct"] == pytest.approx(-3.0)


def test_expired_after_partial():
    """分批后股价一直高于成本价 → 到期平仓

    ⚠️ 顺带一个实盘现象: 若股价原地不动在成本价上, 保本止损单会被反复触及 →
       第一天就按成本价离场 (这符合实盘挂单语义, 不是 bug)。
    """
    kline = _flat_kline(8)
    kline[1] = _bar("20260102", 10.0, 10.25, 9.95, 10.1)      # +2.5% → 卖一半
    for i in range(2, 8):                                       # 后续都在成本价之上
        kline[i] = _bar(f"2026010{i + 1}", 10.1, 10.15, 10.05, 10.1)
    trade = simulate_trade(kline, signal_index=0, holding_days=6,
                           partial_take_profit_pct=2.0, partial_take_profit_ratio=0.5)
    assert trade["exit_reason"] == EXIT_EXPIRED
    assert trade["partial_ratio"] == 0.5
    assert trade["return_pct"] == pytest.approx(1.5)           # 1.0 + 0.5 × 1.0%


def test_partial_then_cost_stop_when_price_returns_to_cost():
    """分批后股价跌回成本价 → 保本止损 (不是 -3% 止损)"""
    kline = _flat_kline(8)
    kline[1] = _bar("20260102", 10.0, 10.25, 9.95, 10.1)
    kline[2] = _bar("20260103", 10.0, 10.05, 9.99, 10.0)      # 摸回成本价
    trade = simulate_trade(kline, signal_index=0, holding_days=6,
                           partial_take_profit_pct=2.0, partial_take_profit_ratio=0.5)
    assert trade["exit_reason"] == EXIT_STOP_LOSS
    assert trade["exit_price"] == pytest.approx(10.0)
    assert trade["return_pct"] == pytest.approx(1.0)


def test_summarize_counts_partial():
    trades = [
        {"return_pct": 3.5, "exit_reason": EXIT_TAKE_PROFIT, "holding_days": 2,
         "max_gain_pct": 6.0, "max_drawdown_pct": -1.0, "partial_ratio": 0.5},
        {"return_pct": -3.0, "exit_reason": EXIT_STOP_LOSS, "holding_days": 3,
         "max_gain_pct": 1.0, "max_drawdown_pct": -4.0, "partial_ratio": 0.0},
    ]
    s = summarize_trades(trades)
    assert s["partial_count"] == 1
    assert s["partial_rate"] == pytest.approx(50.0)

"""
test_observe_exit.py — 观察期离场 (主观「苗头不对」的量化版) 单元测试

口径 (tools/analysis/trade_simulator.py):
  - 浮盈达 +激活% → **次日**起进入观察期 (用户原话「我一看隔天苗头不对我就卖掉」)
  - 收盘价满足条件 → 按收盘价离场
      ma_break  : 跌破 MA5 (短期均线破位)
      down_day  : 低于前一日收盘 (连涨中断)
      breakeven : 跌回入场价 (保本)

跑: bash tools/with_venv.sh python -m pytest tests/unit/test_observe_exit.py -q
"""
import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))

from tools.analysis.trade_simulator import (
    EXIT_OBSERVE_EXIT,
    EXIT_TAKE_PROFIT,
    OBSERVE_BREAKEVEN,
    OBSERVE_DOWN_DAY,
    OBSERVE_MA_BREAK,
    simulate_trade,
    summarize_trades,
)


def _bar(date, open_, high, low, close):
    return {"trade_date": date, "open": open_, "high": high, "low": low, "close": close}


def _kline(rows):
    """rows: [(date, open, high, low, close), ...]"""
    return [_bar(*r) for r in rows]


def test_observe_disabled_is_unchanged():
    """未启用观察期 → 行为与原口径一致"""
    kline = _kline([
        ("20260101", 10.0, 10.0, 10.0, 10.0),
        ("20260102", 10.0, 10.3, 9.95, 10.0),
        ("20260103", 10.0, 10.05, 9.5, 9.6),
        ("20260104", 9.6, 9.7, 9.5, 9.6),
        ("20260105", 9.6, 9.7, 9.5, 9.6),
        ("20260106", 9.6, 9.7, 9.5, 9.6),
    ])
    trade = simulate_trade(kline, signal_index=0, holding_days=5)
    assert trade["exit_reason"] != EXIT_OBSERVE_EXIT


def test_observe_starts_from_next_day():
    """浮盈达 +2% 当天**不**判苗头 → 次日才判 (用户原话「隔天」)"""
    kline = _kline([
        ("20260101", 10.0, 10.0, 10.0, 10.0),
        ("20260102", 10.0, 10.3, 9.95, 10.0),   # 冲到 +3% → 激活, 但当天不判
        ("20260103", 10.0, 10.0, 9.9, 9.9),     # 次日: 收盘 9.9 < 前日 10.0 → down_day 触发
        ("20260104", 9.9, 9.9, 9.8, 9.85),
        ("20260105", 9.85, 9.9, 9.8, 9.85),
        ("20260106", 9.85, 9.9, 9.8, 9.85),
    ])
    trade = simulate_trade(kline, signal_index=0, holding_days=5,
                           observe_activation_pct=2.0, observe_exit_mode=OBSERVE_DOWN_DAY)
    assert trade["exit_reason"] == EXIT_OBSERVE_EXIT
    assert trade["exit_date"] == "20260103"
    assert trade["return_pct"] == pytest.approx(-1.0)


def test_ma_break_exit():
    """跌破 MA5 → 按收盘价离场"""
    kline = _kline([
        ("20260101", 10.0, 10.0, 10.0, 10.0),
        ("20260102", 10.0, 10.0, 10.0, 10.0),
        ("20260103", 10.0, 10.0, 10.0, 10.0),
        ("20260104", 10.0, 10.0, 10.0, 10.0),
        ("20260105", 10.0, 10.3, 9.95, 10.2),   # 冲到 +3% → 激活
        ("20260106", 10.2, 10.2, 9.8, 9.85),    # 收盘 9.85 < MA5 (≈10.1) → 触发
        ("20260107", 9.85, 9.9, 9.8, 9.85),
        ("20260108", 9.85, 9.9, 9.8, 9.85),
    ])
    trade = simulate_trade(kline, signal_index=0, holding_days=6,
                           observe_activation_pct=2.0, observe_exit_mode=OBSERVE_MA_BREAK)
    assert trade["exit_reason"] == EXIT_OBSERVE_EXIT
    assert trade["exit_date"] == "20260106"
    assert trade["return_pct"] == pytest.approx(-1.5)


def test_breakeven_exit_guarantees_no_loss():
    """观察期「跌回成本价」→ 按成本价卖, 这笔不亏"""
    kline = _kline([
        ("20260101", 10.0, 10.0, 10.0, 10.0),
        ("20260102", 10.0, 10.3, 9.95, 10.2),   # +3% → 激活
        ("20260103", 10.2, 10.2, 9.9, 9.95),    # 收盘 9.95 < 入场 10.0 → 保本走
        ("20260104", 9.95, 10.0, 9.9, 9.95),
        ("20260105", 9.95, 10.0, 9.9, 9.95),
        ("20260106", 9.95, 10.0, 9.9, 9.95),
    ])
    trade = simulate_trade(kline, signal_index=0, holding_days=5,
                           observe_activation_pct=2.0, observe_exit_mode=OBSERVE_BREAKEVEN)
    assert trade["exit_reason"] == EXIT_OBSERVE_EXIT
    assert trade["return_pct"] == pytest.approx(-0.5)   # 收盘 9.95 略低于成本
    assert trade["return_pct"] > -3.0


def test_stop_loss_beats_observe_same_day():
    """同一天盘中已破 -3% → 止损 (盘中先发生), 不走观察期"""
    kline = _kline([
        ("20260101", 10.0, 10.0, 10.0, 10.0),
        ("20260102", 10.0, 10.3, 9.95, 10.2),   # +3% → 激活
        ("20260103", 10.2, 10.2, 9.5, 9.6),     # 盘中破 -3% → 止损
        ("20260104", 9.6, 9.7, 9.5, 9.6),
        ("20260105", 9.6, 9.7, 9.5, 9.6),
        ("20260106", 9.6, 9.7, 9.5, 9.6),
    ])
    trade = simulate_trade(kline, signal_index=0, holding_days=5,
                           observe_activation_pct=2.0, observe_exit_mode=OBSERVE_BREAKEVEN)
    assert trade["exit_reason"] != EXIT_OBSERVE_EXIT
    assert trade["return_pct"] == pytest.approx(-3.0)


def test_take_profit_beats_observe_same_day():
    """同一天冲到 +5% → 止盈 (比观察期离场更优)"""
    kline = _kline([
        ("20260101", 10.0, 10.0, 10.0, 10.0),
        ("20260102", 10.0, 10.3, 9.95, 10.2),   # +3% → 激活
        ("20260103", 10.2, 10.6, 10.1, 10.3),   # 冲到 +5% → 止盈
        ("20260104", 10.3, 10.4, 10.2, 10.3),
        ("20260105", 10.3, 10.4, 10.2, 10.3),
        ("20260106", 10.3, 10.4, 10.2, 10.3),
    ])
    trade = simulate_trade(kline, signal_index=0, holding_days=5,
                           observe_activation_pct=2.0, observe_exit_mode=OBSERVE_MA_BREAK)
    assert trade["exit_reason"] == EXIT_TAKE_PROFIT
    assert trade["return_pct"] == pytest.approx(5.0)


def test_summarize_counts_observe_exit():
    trades = [
        {"return_pct": 1.0, "exit_reason": EXIT_OBSERVE_EXIT, "holding_days": 3,
         "max_gain_pct": 3.0, "max_drawdown_pct": -1.0, "partial_ratio": 0.0},
        {"return_pct": 5.0, "exit_reason": EXIT_TAKE_PROFIT, "holding_days": 2,
         "max_gain_pct": 6.0, "max_drawdown_pct": -1.0, "partial_ratio": 0.0},
    ]
    s = summarize_trades(trades)
    assert s["observe_exit_count"] == 1
    assert s["observe_exit_rate"] == pytest.approx(50.0)

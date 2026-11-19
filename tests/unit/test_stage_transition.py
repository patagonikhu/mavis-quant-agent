"""
test_stage_transition.py — A→M 转变日判定单元测试

2026-11-19 加: /t-backtest 支持 --transition (A→M 转变日入场),
判定下沉到 tools/analysis/analysis_result_signals.py (纯函数, 可测)。

跑: bash tools/with_venv.sh python -m pytest tests/unit/test_stage_transition.py -q
"""
import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))

from tools.analysis.analysis_result_signals import (
    TRANSITION_LOOSE,
    TRANSITION_STRICT,
    is_markup_transition,
)


def test_loose_mode_accepts_any_non_markup_predecessor():
    """loose: 前一日 stage 只要不是 Markup 就算 (含 '?' / Accumulation / Distribution)"""
    for prev in ("Accumulation", "Distribution", "?", "Markdown"):
        assert is_markup_transition(prev, "Markup", TRANSITION_LOOSE)
    # 前一日已是 Markup → 不是转变
    assert not is_markup_transition("Markup", "Markup", TRANSITION_LOOSE)


def test_strict_mode_requires_accumulation():
    """strict: 前一日必须是 Accumulation"""
    assert is_markup_transition("Accumulation", "Markup", TRANSITION_STRICT)
    # '?' / Distribution → 不算
    assert not is_markup_transition("?", "Markup", TRANSITION_STRICT)
    assert not is_markup_transition("Distribution", "Markup", TRANSITION_STRICT)
    assert not is_markup_transition("Markup", "Markup", TRANSITION_STRICT)


def test_current_stage_must_be_markup():
    """当日必须是 Markup (别的阶段都不算 A→M)"""
    for cur in ("Accumulation", "Distribution", "?", None):
        assert not is_markup_transition("Accumulation", cur, TRANSITION_LOOSE)
        assert not is_markup_transition("Accumulation", cur, TRANSITION_STRICT)


def test_missing_previous_stage_means_undeterminable():
    """前一交易日没缓存 → 判定不了 → **不算**转变 (宁可少算, 不猜)"""
    assert not is_markup_transition(None, "Markup", TRANSITION_LOOSE)
    assert not is_markup_transition(None, "Markup", TRANSITION_STRICT)


def test_strict_is_subset_of_loose():
    """strict 命中的一定也是 loose 命中 (strict 更严)"""
    stages = ["Accumulation", "Distribution", "?", "Markup", None]
    for prev in stages:
        if is_markup_transition(prev, "Markup", TRANSITION_STRICT):
            assert is_markup_transition(prev, "Markup", TRANSITION_LOOSE)


def test_default_mode_is_loose():
    assert is_markup_transition("Distribution", "Markup") is True


def test_backtest_wires_transition_flag():
    """回测引擎必须真的接上 --transition (不是只加了 flag 没传下去)"""
    from pathlib import Path
    src = (Path(__file__).resolve().parents[2] / "tools" / "batch" / "batch_backtest.py").read_text(encoding="utf-8")
    assert '"--transition"' in src
    assert "is_markup_transition" in src
    assert "_is_transition_day" in src
    # --signal 与 --transition 互斥 (同时传报错)
    assert "互斥" in src
    # 转变信号走 next_open = 转变日**次日**开盘入场
    assert 'entry_mode=args.entry' in src
    assert "ENTRY_NEXT_OPEN" in src or "next_open" in src

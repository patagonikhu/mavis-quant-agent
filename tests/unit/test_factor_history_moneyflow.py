"""
test_factor_history_moneyflow.py — 因子历史表的资金流列单元测试

2026-11-19 加: 用户「在历史因子显示最近几天是不是有资金进来, 进了多少」
  - 两列: 资金流(5日) = 近 5 日净流入累计 (亿元) / 资金流占比 = 净流入 ÷ 近 5 日成交额 (%)

⚠️ 最容易错的是**单位**: moneyflow 的 amount 是**万元**, daily.amount 是**千元** (差 10 倍)

跑: bash tools/with_venv.sh python -m pytest tests/unit/test_factor_history_moneyflow.py -q
"""
import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))

from tools.storage.store import moneyflow_ratio_pct


def test_ratio_unit_conversion():
    """万元 vs 千元: 占比% = net(万元) × 10 / 成交额(千元)

    手算校验 (002371.SZ 20261118 5 日窗口):
        net = +325 万 (= 325 万元 = 3,249,900 元)
        turnover = 32,101,275 千 (= 32,101,275,000 元 = 321 亿)
        占比 = 0.0101%
    """
    assert moneyflow_ratio_pct(325.0, 32_101_275.0) == pytest.approx(0.01, abs=0.001)


def test_ratio_ten_percent_case():
    """净流入 1000 万 / 成交额 100 万千(=10亿) → 1000×10/1,000,000 = 1%"""
    assert moneyflow_ratio_pct(1000.0, 1_000_000.0) == pytest.approx(1.0)


def test_ratio_negative_flow():
    assert moneyflow_ratio_pct(-5000.0, 1_000_000.0) == pytest.approx(-5.0)


def test_ratio_missing_inputs_returns_none():
    assert moneyflow_ratio_pct(None, 1_000_000.0) is None
    assert moneyflow_ratio_pct(1000.0, None) is None
    assert moneyflow_ratio_pct(1000.0, 0) is None
    assert moneyflow_ratio_pct(None, None) is None


def test_factor_history_header_has_moneyflow_columns():
    """因子历史表要有 2 列资金流, 且 sep 列数跟 header 一致"""
    from tools.render.report_renderer import FACTOR_HISTORY_HEADER, FACTOR_HISTORY_SEP
    assert "资金流(5日)" in FACTOR_HISTORY_HEADER
    assert "资金流占比" in FACTOR_HISTORY_HEADER
    assert FACTOR_HISTORY_HEADER.count("|") == FACTOR_HISTORY_SEP.count("|")


def test_moneyflow_columns_position():
    """资金流 2 列位置: 「行业子事件(日/周)」之后、「RSI6」之前 (2026-11-19 用户定调)"""
    from tools.render.report_renderer import FACTOR_HISTORY_HEADER
    cols = [c.strip() for c in FACTOR_HISTORY_HEADER.strip("|").split("|")]
    i_ind_se = cols.index("行业子事件(日/周)")
    i_mf = cols.index("资金流(5日)")
    i_ratio = cols.index("资金流占比")
    i_rsi = cols.index("RSI6")
    assert i_ind_se < i_mf < i_ratio < i_rsi


def test_moneyflow_format_in_row():
    """行渲染: 净流入万元 → 亿元; 占比 → 百分比"""
    from tools.render.report_renderer import _format_factor_row
    row = {
        "date": "20261118", "close": 574.0,
        "wyckoff_daily": ("A", "x"), "wyckoff_weekly": ("M", "y"),
        "ma5_slope": None, "ma20_slope": None,
        "moneyflow_net_5d": 325.0,        # 万元
        "moneyflow_ratio_5d": 0.01,
    }
    line = _format_factor_row([row], 0)
    assert line is not None
    assert "+0.03亿" in line      # 325 万 = 0.0325 亿
    assert "+0.01%" in line


def test_moneyflow_missing_shows_dash():
    from tools.render.report_renderer import _format_factor_row
    row = {
        "date": "20261118", "close": 574.0,
        "wyckoff_daily": ("A", "x"), "wyckoff_weekly": ("M", "y"),
        "ma5_slope": None, "ma20_slope": None,
    }
    line = _format_factor_row([row], 0)
    assert line is not None
    assert "| — | — |" in line or "|—|—|" in line


def test_compute_factor_history_has_moneyflow_fields():
    """计算层必须产出 moneyflow_net_5d / moneyflow_ratio_5d 两个字段"""
    import inspect
    from tools.analysis import analysis_result_signals as m
    src = inspect.getsource(m.compute_factor_history)
    assert "moneyflow_net_5d" in src
    assert "moneyflow_ratio_5d" in src
    assert "batch_load_moneyflow" in src
    assert "moneyflow_ratio_pct" in src


def test_turnover_amplification_column():
    """成交额放大率列: 前20日累计成交额 ÷ 再前20日累计成交额"""
    from tools.render.report_renderer import FACTOR_HISTORY_HEADER, FACTOR_HISTORY_SEP
    assert "成交额放大率" in FACTOR_HISTORY_HEADER
    assert FACTOR_HISTORY_HEADER.count("|") == FACTOR_HISTORY_SEP.count("|")


def test_turnover_amplification_position():
    """跟资金流 2 列连着: 3 列都在「行业子事件(日/周)」之后、「RSI6」之前"""
    from tools.render.report_renderer import FACTOR_HISTORY_HEADER
    cols = [c.strip() for c in FACTOR_HISTORY_HEADER.strip("|").split("|")]
    i_ind_se = cols.index("行业子事件(日/周)")
    i_mf = cols.index("资金流(5日)")
    i_ratio = cols.index("资金流占比")
    i_amp = cols.index("成交额放大率")
    i_rsi = cols.index("RSI6")
    assert i_ind_se < i_mf < i_ratio < i_amp < i_rsi


def test_turnover_amplification_format():
    """渲染: 倍数 + 档位着色 (>=1.3 绿 / <0.8 红)"""
    from tools.render.report_renderer import _format_factor_row
    base = {"date": "20261118", "close": 574.0,
            "wyckoff_daily": ("A", "x"), "wyckoff_weekly": ("M", "y"),
            "ma5_slope": None, "ma20_slope": None}
    hot = _format_factor_row([{**base, "turnover_amplification": 1.85}], 0)
    cold = _format_factor_row([{**base, "turnover_amplification": 0.62}], 0)
    mid = _format_factor_row([{**base, "turnover_amplification": 1.10}], 0)
    assert "🟢1.85×" in hot
    assert "🔴0.62×" in cold
    assert "1.10×" in mid and "🟢" not in mid


def test_turnover_amplification_missing_shows_dash():
    from tools.render.report_renderer import _format_factor_row
    base = {"date": "20261118", "close": 574.0,
            "wyckoff_daily": ("A", "x"), "wyckoff_weekly": ("M", "y"),
            "ma5_slope": None, "ma20_slope": None}
    line = _format_factor_row([base], 0)
    assert line is not None
    assert "×" not in line


def test_compute_factor_history_has_turnover_amplification():
    import inspect
    from tools.analysis import analysis_result_signals as m
    src = inspect.getsource(m.compute_factor_history)
    assert "turnover_amplification" in src
    assert "_amp_window" in src

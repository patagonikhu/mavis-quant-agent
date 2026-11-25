"""
test_stage_factor_gates.py — stage_factor 三个阶段门的独立单测

2026-11-23 加: stage_factor.py 重构后 `wyckoff_judge` 拆成
`_extract_base` / `_eval_accumulation` / `_eval_markup` / `_eval_distribution`
/ `_resolve_stage` / `_build_output` 六个可独立调用的部件,
本文件针对这些部件做**不依赖数据库**的纯逻辑单测。

跑: bash tools/with_venv.sh python -m pytest tests/unit/test_stage_factor_gates.py -q
"""
import os
import re
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))

from tools.factors.wyckoff.helpers import UPTREND_DEV_MA200_MIN
from tools.factors.wyckoff.stage_factor import (
    MARKUP_ANGLE_MIN,
    _eval_accumulation,
    _eval_distribution,
    _eval_markup,
    _extract_base,
    _resolve_stage,
)


# ---------------------------------------------------------------------------
# 构造器
# ---------------------------------------------------------------------------

def _mk_arrs(n=260, close=10.0, ma200_true=None, ma_window=None):
    """造一份最小可用的预算数组 (够 _extract_base 跑通)"""
    ma200_true = close * 1.1 if ma200_true is None else ma200_true
    ma_window = close * 1.05 if ma_window is None else ma_window
    flat = [close] * n
    return {
        'closes': flat,
        'lows': flat,
        'ma20': flat,
        'ma50': flat,
        'ma60': flat,
        'ma200': [ma200_true] * n,
        'ma_window': [ma_window] * n,
        'slope_60': [0.0] * n,
        'trend_30': [0.0] * n,
        # 2026-11-24 加: rally 口径 (从区间最低收盘价起算的涨幅) ——
        #   fallback2 的**上涨分支**改用这两个值, 跌势分支仍用 slope_60 / trend_30。
        'rally_60': [0.0] * n,
        'rally_30': [0.0] * n,
        'rmin_l_pos': [close * 0.8] * n,
        'rmax_h_pos': [close * 1.2] * n,
        'vol5': [1000.0] * n,
        'vol60': [1000.0] * n,
        'vol3': [1000.0] * n,
        'vol20': [1000.0] * n,
        'vol_ref_120_20': [1000.0] * n,
        'vol10': [1000.0] * n,
        'vol_ref_30_10': [1000.0] * n,
        'rmin_l_250': [close * 0.8] * n,
        'rmin_l_20': [close * 0.8] * n,
    }


def _base(arrs=None, i=200, sub_events=None, **over):
    """造一份 WyckoffBase (默认值 = 什么都不成立)"""
    arrs = arrs if arrs is not None else _mk_arrs()
    b = dict(
        i=i, arrs=arrs, sub_events=sub_events if sub_events is not None else set(),
        window=250, period_label='daily',
        p=10.0, ma20=10.0, ma50=10.0, ma60=10.0,
        ma200=10.0, ma200_true=11.0, ma200_gap=11.0,
        ma50_prev=10.0, ma200_prev=11.0, ma50_5d_ago=10.0,
        dev_ma20=0.0, dev_ma60=0.0, dev_ma200=0.0,
        slope_60=0.0, trend_30=0.0,
        rally_60=0.0, rally_30=0.0, start_min_pct=5.0,
        ma50_angle_5d=0.0, ma_gap_pct_above=0.0, is_uptrend=False,
        recent_low=8.0, recent_high=12.0, pos_pct=50.0,
        golden_cross_recent=False, above_ma200=False, above_ma200_sustained=False,
        vol_shrink=False, vol_dry_3d_consecutive=False,
    )
    b.update(over)
    from tools.factors.wyckoff.stage_factor import WyckoffBase
    return WyckoffBase(**b)


# ---------------------------------------------------------------------------
# _extract_base
# ---------------------------------------------------------------------------

def test_extract_base_keeps_three_ma200_sources_apart():
    """ma200(window 250) / ma200_true(真 MA200) / ma200_gap(Markup 基准) 三者不能混"""
    arrs = _mk_arrs(ma200_true=11.0, ma_window=10.5)
    b = _extract_base(200, arrs, set(), 250, 'daily')
    assert b.ma200 == 10.5          # window 均线 → dev_ma200 用它
    assert b.ma200_true == 11.0     # 真 MA200
    assert b.ma200_gap == 11.0      # i>=199 → Markup 基准 = 真 MA200
    # dev_ma200 的分母是 window 均线, 不是真 MA200
    assert b.dev_ma200 == pytest.approx((10.0 / 10.5 - 1) * 100)


def test_extract_base_ma200_gap_falls_back_to_ma60_before_warmup():
    """i<199 → ma200_gap 退 ma60, 与 ma200 变量降级策略一致"""
    arrs = _mk_arrs(ma200_true=11.0, ma_window=10.5)
    b = _extract_base(100, arrs, set(), 250, 'daily')
    assert b.ma200 == 10.0          # i<199 → ma200 退 ma60
    assert b.ma200_gap == 10.0      # i<199 → ma200_gap 退 ma60


def test_extract_base_returns_none_out_of_range():
    arrs = _mk_arrs()
    assert _extract_base(0, arrs, set(), 250, 'daily') is None
    assert _extract_base(len(arrs['closes']), arrs, set(), 250, 'daily') is None


def test_is_uptrend_uses_shared_dev_ma200_constant():
    """is_uptrend 的 dev_ma200 门槛必须走 helpers.UPTREND_DEV_MA200_MIN (-12)"""
    arrs = _mk_arrs()
    # 2026-11-24: 方向口径统一成 rally (从区间最低收盘价起算), 门槛 RALLY_START_MIN_PCT = 5
    arrs['rally_60'] = [8.0] * 260
    arrs['rally_30'] = [8.0] * 260

    # 乖离 -10% → 高于门槛 (-12) → is_uptrend 成立
    arrs['ma_window'] = [10.0 / (1 - 0.10)] * 260
    b = _extract_base(200, arrs, set(), 250, 'daily')
    assert b.dev_ma200 == pytest.approx(-10.0, abs=0.01)
    assert b.is_uptrend is True

    # 乖离 -20% → 低于门槛 → 不成立
    arrs['ma_window'] = [10.0 / (1 - 0.20)] * 260
    b = _extract_base(200, arrs, set(), 250, 'daily')
    assert b.dev_ma200 == pytest.approx(-20.0, abs=0.01)
    assert b.is_uptrend is False

    assert UPTREND_DEV_MA200_MIN == -12.0


def test_ma200_tolerance_pct_is_single_source():
    """2026-11-25: MA200 容忍度统一成一个变量 —— dev_ma200 门槛跟 MA50 容差互为补数。

    MA200_TOLERANCE_PCT = 12 → UPTREND_DEV_MA200_MIN = -12, MA50_MA200_TOLERANCE = 0.88
    改一个数, 两条判定同步生效 (不用改两个地方)。
    """
    from tools.factors.wyckoff.helpers import (
        MA200_TOLERANCE_PCT, MA50_MA200_TOLERANCE, UPTREND_DEV_MA200_MIN,
    )
    assert MA200_TOLERANCE_PCT == 12.0
    assert UPTREND_DEV_MA200_MIN == -MA200_TOLERANCE_PCT
    assert MA50_MA200_TOLERANCE == pytest.approx(1 - MA200_TOLERANCE_PCT / 100)


# ---------------------------------------------------------------------------
# _eval_markup
# ---------------------------------------------------------------------------

def test_markup_strict_gate_scores_three_plus_bonuses():
    b = _base(golden_cross_recent=True, above_ma200_sustained=True,
              ma_gap_pct_above=1.0, is_uptrend=True,
              ma50_angle_5d=MARKUP_ANGLE_MIN, sub_events={'SOS'})
    v = _eval_markup(b)
    assert v.gate_strict is True
    assert v.score == 5          # 3 (严格门) + 1 (SOS) + 1 (角度)
    assert v.detail['gate_strict'] is True


def test_markup_angle_exactly_at_threshold_counts():
    """角度 == MARKUP_ANGLE_MIN (含等号) → 加分成立"""
    b = _base(golden_cross_recent=True, above_ma200_sustained=True,
              ma_gap_pct_above=1.0, is_uptrend=True,
              ma50_angle_5d=MARKUP_ANGLE_MIN)
    assert _eval_markup(b).score == 4      # 3 + 1


def test_markup_extra_is_independent_of_weak_gate():
    """加分线是独立 if → 可与弱信号门同时成立 (分数叠加, channel 多值)"""
    b = _base(above_ma200=True, ma_gap_pct_above=1.0, is_uptrend=True,
              dev_ma20=6.0, pos_pct=70.0)
    v = _eval_markup(b)
    assert v.gate_weak is True
    assert v.gate_extra is True
    assert v.score == 2          # 弱信号 +1 + 加分线 +1


def test_markup_gates_computed_even_when_not_markup():
    """三层门无条件计算 (非 Markup 票也能看到门成没成立)"""
    b = _base(above_ma200=True, ma_gap_pct_above=1.0, is_uptrend=True)
    v = _eval_markup(b)
    assert v.gate_weak is True
    assert v.detail['gate_weak'] is True


# ---------------------------------------------------------------------------
# _eval_accumulation
# ---------------------------------------------------------------------------

def test_accum_weak_hit_records_only_first_match():
    """A/B/C 是 OR 关系但走 elif 链 → 只记第一条成立的"""
    b = _base(slope_60=1.0, pos_pct=50.0, dev_ma200=-10.0,
              sub_events={'Spring'})
    v = _eval_accumulation(b)
    assert v.detail['weak_A_ok'] is True       # |slope|<8 且 25<pos<75 且有事件
    assert v.detail['weak_B_ok'] is False      # pos<30? 50 → 不成立
    assert v.detail['weak_C_ok'] is False      # pos<30? 50 → 不成立
    assert v.weak_hit == 'A'
    assert v.score == 1


def test_accum_strict_gate_scores_three_plus_bonuses():
    """严格 AND 门通过 → 3 分 + 事件加分 2 + 短期均线加分 1"""
    arrs = _mk_arrs(n=260, close=10.0)
    arrs['closes'] = [10.0] * 260
    arrs['lows'] = [10.0] * 260
    arrs['ma60'] = [11.0] * 260                # dev_ma60 < 0 → 短期均线加分成立
    arrs['rmin_l_250'] = [10.0] * 260          # period_low = 10
    arrs['rmin_l_20'] = [10.0] * 260
    arrs['vol20'] = [500.0] * 260              # 缩量比 0.5 < 0.75
    arrs['vol_ref_120_20'] = [1000.0] * 260
    b = _extract_base(200, arrs, {'Spring'}, 250, 'daily')
    v = _eval_accumulation(b)
    assert v.abc_pass is True
    assert v.detail['pass_all'] is True
    assert v.score == 6          # 3 + 2 (事件) + 1 (dev_ma20<5 且 dev_ma60<0)
    assert v.stage_detail in ('Accum_A', 'Accum_B', 'Accum_C')


def test_accum_strict_gate_beats_weak_chain():
    """严格门成立时弱信号链不执行 (weak_hit 为空)"""
    arrs = _mk_arrs(n=260, close=10.0)
    arrs['rmin_l_250'] = [10.0] * 260
    arrs['rmin_l_20'] = [10.0] * 260
    arrs['vol20'] = [500.0] * 260
    arrs['vol_ref_120_20'] = [1000.0] * 260
    b = _extract_base(200, arrs, {'Spring'}, 250, 'daily')
    v = _eval_accumulation(b)
    assert v.abc_pass is True
    assert v.weak_hit == ''


# ---------------------------------------------------------------------------
# _eval_distribution
# ---------------------------------------------------------------------------

def test_distribution_start_scores_three_plus_bonuses():
    b = _base(dev_ma200=35.0, vol_dry_3d_consecutive=True,
              sub_events={'UTAD', 'EVR'})
    v = _eval_distribution(b)
    assert v.start is True
    assert v.score == 5          # 3 + 1 (UTAD) + 1 (EVR)
    assert v.utad is True
    assert v.stage_detail == 'UTAD'


def test_distribution_weak_scores_two():
    b = _base(dev_ma200=20.0, vol_shrink=True, sub_events={'EVR'})
    v = _eval_distribution(b)
    assert v.start is False
    assert v.weak is True
    assert v.score == 2          # 弱信号 2 + 事件加分? EVR 不在 (DistributionStart,UTAD) 里
    assert v.utad is False


# ---------------------------------------------------------------------------
# _resolve_stage
# ---------------------------------------------------------------------------

def _verdicts(accum_score=0, markup_score=0, dist_score=0,
              abc=False, weak_hit='', gate_strict=False, gate_weak=False,
              gate_extra=False, d_start=False, d_weak=False, d_utad=False):
    from tools.factors.wyckoff.stage_factor import (
        AccumVerdict, DistributionVerdict, MarkupVerdict,
    )
    a = AccumVerdict(score=accum_score, detail={}, abc_pass=abc,
                     weak_hit=weak_hit, b_test_count=0, stage_detail='',
                     period_low=0.0, recent_20_low=None,
                     vol_recent_avg=0.0, vol_baseline_avg=0.0)
    m = MarkupVerdict(score=markup_score, detail={}, gate_strict=gate_strict,
                      gate_weak=gate_weak, gate_extra=gate_extra)
    d = DistributionVerdict(score=dist_score, detail={}, start=d_start,
                            weak=d_weak, utad=d_utad, stage_detail='')
    return a, m, d


def test_resolve_stage_tie_prefers_accumulation():
    """scores 相等 → max() 取字典序第一个 (Accumulation)"""
    a, m, d = _verdicts(accum_score=3, markup_score=3)
    stage, channel, scores = _resolve_stage(_base(), a, m, d)
    assert stage == 'Accumulation'
    assert scores['Accumulation'] == 3


def test_resolve_stage_markup_channel_joins_with_plus():
    """弱信号 + 加分线同时成立 → channel = 'main_weak+main_extra'"""
    a, m, d = _verdicts(markup_score=2, gate_weak=True, gate_extra=True)
    stage, channel, _ = _resolve_stage(_base(), a, m, d)
    assert stage == 'Markup'
    assert channel == 'main_weak+main_extra'


def test_resolve_stage_distribution_channel_joins_with_plus():
    a, m, d = _verdicts(dist_score=5, d_start=True, d_utad=True)
    stage, channel, _ = _resolve_stage(_base(), a, m, d)
    assert stage == 'Distribution'
    assert channel == 'main_strict+main_extra'


def test_resolve_stage_fallback1_writes_back_scores():
    """主路径全 0 → fallback1 命中 → scores['Markup'] 写回 1"""
    a, m, d = _verdicts()
    b = _base(rally_60=8.0, rally_30=8.0, dev_ma200=0.0, ma50=11.0, ma200=10.0)
    stage, channel, scores = _resolve_stage(b, a, m, d)
    assert stage == 'Markup'
    assert channel == 'fallback1'
    assert scores['Markup'] == 1


def test_resolve_stage_fallback2_accum_branch_removed():
    """2026-11-24: 方向口径统一成 rally 后, fallback2 的「跌势 → Accumulation」分支
    恒假 (rally 恒 >= 0) → **已删除** (死代码立即删)。

    「还在底部」的语义改由 weak_A 承担 (`rally_60 < 8` = 从 60 日低点涨不到 8%)。
    """
    a, m, d = _verdicts()
    b = _base(slope_60=-8.0, trend_30=-8.0, rally_60=0.0, rally_30=0.0,
              sub_events={'Spring'})
    stage, channel, _ = _resolve_stage(b, a, m, d)
    # 入口要求 rally_60 > 5 → 不成立 → 不会落到任何 fallback2 分支
    assert channel != 'fallback2_accum'
    assert stage in ('?', 'Accumulation')


def test_resolve_stage_fallback2_markup_uses_rally_not_slope():
    """2026-11-24: fallback2 的**上涨分支**改用 rally 口径 (从区间最低收盘价起算)。

    旧口径 (slope_60>5 且 trend_30>5) 在这种票上判不出来:
      slope_60 = -9.2 (固定起点前收盘价是 60 天前的高位 → 起点后的回落把涨幅吃掉)
      trend_30 = -4.9 (差 0.1 没到 -5)
      rally_60 = +13.6 (从 60 日最低收盘价起算) → 判 Markup
    (真实案例: 600885 宏发股份 20261104)
    """
    a, m, d = _verdicts()
    # ma50 < ma200 → fallback1 的「MA50 够到 MA200」不成立 → 不会抢在 fallback2 前面
    b = _base(slope_60=-9.2, trend_30=-4.9, rally_60=13.6, rally_30=6.1,
              ma50=9.0, ma200=10.0, dev_ma200=-30.0, sub_events={'SOS'})
    stage, channel, scores = _resolve_stage(b, a, m, d)
    assert stage == 'Markup'
    assert channel == 'fallback2_markup'
    assert scores['Markup'] == 1


def test_resolve_stage_fallback2_markup_still_needs_rally_both_sides():
    """rally_30 不够 → 上涨分支不成立, 且不误落到跌势分支 → stage '?'"""
    a, m, d = _verdicts()
    b = _base(slope_60=-9.2, trend_30=-4.9, rally_60=13.6, rally_30=2.0,
              sub_events={'SOS'})
    stage, channel, _ = _resolve_stage(b, a, m, d)
    assert stage == '?'
    assert channel == 'fb2_base_unresolved'


def test_resolve_stage_fallback2_accum_branch_ignores_rally():
    """rally 够大 → 命中上涨分支 (fallback2 只剩这一个出口)"""
    a, m, d = _verdicts()
    b = _base(slope_60=-8.0, trend_30=-8.0, rally_60=20.0, rally_30=15.0,
              ma50=9.0, ma200=10.0, dev_ma200=-30.0, sub_events={'Spring'})
    stage, channel, _ = _resolve_stage(b, a, m, d)
    assert stage == 'Markup'
    assert channel == 'fallback2_markup'


# ---------------------------------------------------------------------------
# weak_A 的 rally 排除条件 (2026-11-24)
# ---------------------------------------------------------------------------

def test_weak_A_uses_rally_not_slope():
    """2026-11-24: weak_A 的斜率条件换成 rally 口径 → `rally_60 < 8`。

    真实案例: 600885 宏发股份 20261105
      旧: slope_60 = -7.85 (abs < 8 ✓) / pos_pct = 57.9 ✓ / 有 Spring ✓
          → weak_A 成立 → 主路径 Accumulation 压掉 fallback2 → 阶段从 M 翻成 A
          (价格当天 +1.49%, 离 60 日低点 +15.31% —— 涨了反而 M→A)
      新: rally_60 = 15.31 (≥ 8 → weak_A 不成立) → 落到 fallback2 的 rally 上涨分支 → Markup
    """
    from tools.factors.wyckoff.stage_factor import _eval_accumulation
    a, m, d = _verdicts()
    b = _base(slope_60=-7.85, trend_30=-3.69, rally_60=15.31, rally_30=15.31,
              pos_pct=57.9, ma50=9.0, ma200=10.0, dev_ma200=-30.0,
              sub_events={'Spring'})
    ac = _eval_accumulation(b)
    assert ac.detail['weak_A_ok'] is False
    assert ac.score == 0
    # 落到 fallback2 的 rally 上涨分支 → Markup
    stage, channel, _ = _resolve_stage(b, a, m, d)
    assert stage == 'Markup'
    assert channel == 'fallback2_markup'


def test_weak_A_still_fires_when_still_at_bottom():
    """rally_60 < 8 (还在底部) → weak_A 照常成立 (别把这条信号打死)"""
    from tools.factors.wyckoff.stage_factor import _eval_accumulation
    a, m, d = _verdicts(accum_score=1, weak_hit='A')   # weak_A 成立 → Accumulation +1 分
    b = _base(slope_60=-7.85, trend_30=-3.69, rally_60=4.9, rally_30=4.9,
              pos_pct=57.9, sub_events={'Spring'})
    ac = _eval_accumulation(b)
    assert ac.detail['weak_A_ok'] is True
    assert ac.weak_hit == 'A'
    stage, channel, _ = _resolve_stage(b, a, m, d)
    assert stage == 'Accumulation'
    assert channel == 'main_weak_A'


def test_start_min_pct_is_configurable_per_instrument_type():
    """2026-11-24: 「已启动」门槛按标的类型分档 —— ETF 用更小的门槛 (低波品种)。

    同一个 rally 值, 个股门槛 (5%) 下不启动, ETF 门槛 (2.5%) 下启动。
    门槛通过 wyckoff_judge(start_min_pct=...) 传进来, 存在 base.start_min_pct。
    """
    from tools.factors.wyckoff.helpers import RALLY_START_MIN_PCT, RALLY_START_MIN_PCT_ETF
    from tools.factors.wyckoff.stage_factor import _extract_base
    arrs = _mk_arrs(n=260)
    arrs['rally_60'] = [4.0] * 260
    arrs['rally_30'] = [4.0] * 260
    arrs['ma_window'] = [10.0] * 260

    # 个股门槛 5% → rally 4.0 不达标 → is_uptrend 不成立
    b_stock = _extract_base(200, arrs, set(), 250, 'daily', RALLY_START_MIN_PCT)
    assert b_stock.start_min_pct == 5.0
    assert b_stock.is_uptrend is False

    # ETF 门槛 2.5% → rally 4.0 达标 → is_uptrend 成立
    b_etf = _extract_base(200, arrs, set(), 250, 'daily', RALLY_START_MIN_PCT_ETF)
    assert b_etf.start_min_pct == 2.5
    assert b_etf.is_uptrend is True


def test_resolve_stage_unknown_when_nothing_matches():
    a, m, d = _verdicts()
    b = _base(slope_60=0.0, trend_30=0.0, sub_events=set())
    stage, channel, _ = _resolve_stage(b, a, m, d)
    assert stage == '?'
    assert channel == 'none'


# ---------------------------------------------------------------------------
# factor_values 契约
# ---------------------------------------------------------------------------

def test_factor_values_volume_keys_renamed():
    """2026-11-23: factor_values 的两个量能键改成 vol5 / vol60
    (命名规范禁「小写+下划线+数字」后缀; 渲染器只此一处消费)"""
    from tools.factors.wyckoff.stage_factor import wyckoff_judge
    arrs = _mk_arrs(n=260)
    out = wyckoff_judge(200, arrs, set(), 250, 'daily')
    fv = out['factor_values']
    assert 'vol5' in fv and 'vol60' in fv
    # 旧式「下划线+数字」结尾的键名不得残留 (vol_recent_avg / vol_shrink 等不在此列)
    assert not [k for k in fv if re.search(r"_\d$", k)]

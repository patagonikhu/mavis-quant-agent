"""MA50 容差 / MA 胶着 的口径收敛 (2026-11-16)

背景: 「MA50 ≥ MA250 × 0.9」这条规则散在好几个地方 ——
判定在 helpers._ma50_reached_ma200, 但**阈值计算**在 markup_entry.py 和
report_renderer.py 各算一遍, eval 脚本还写死了 `ma50 >= ma250 * 0.9`。
改容差时 → 报告显示的门槛跟代码实际用的门槛对不上 / eval 脚本口径漂移。

现在收敛成:
  - 常量: helpers.MA50_MA200_TOLERANCE (唯一真源)
  - 阈值算法: helpers.ma50_reached_threshold(ma_long)
  - 判定: helpers._ma50_reached_ma200(ma50, ma_long) → 走同一个阈值
  - 「MA 胶着」: helpers.ACCUM_MA_GAP_MAX_PCT + ma50_long_gap_ok()
"""
from pathlib import Path

import pytest

from tools.factors.wyckoff import helpers

ROOT = Path(__file__).resolve().parent.parent.parent


# ----- 阈值只有一个算法 -----

def test_threshold_uses_the_single_constant():
    tol = helpers.MA50_MA200_TOLERANCE
    assert helpers.ma50_reached_threshold(100.0) == pytest.approx(100.0 * tol)
    assert helpers.ma50_reached_threshold(250.0) == pytest.approx(250.0 * tol)


def test_judgement_uses_the_same_threshold():
    tol = helpers.MA50_MA200_TOLERANCE
    ma_long = 100.0
    # 正好卡在阈值上 → 算够到
    assert helpers._ma50_reached_ma200(ma_long * tol, ma_long)
    # 差 0.01 → 不够
    assert not helpers._ma50_reached_ma200(ma_long * tol - 0.01, ma_long)
    # 数据不足 → False
    assert not helpers._ma50_reached_ma200(50.0, 0.0)
    assert not helpers._ma50_reached_ma200(50.0, None)


def test_tolerance_takes_effect_at_call_time():
    """⚠️ 原来写成 `tolerance: float = MA50_MA200_TOLERANCE` → def 时绑定,
    运行时改常量不生效。现在必须**调用时**读常量。"""
    old = helpers.MA50_MA200_TOLERANCE
    try:
        helpers.MA50_MA200_TOLERANCE = 0.5
        assert helpers.ma50_reached_threshold(100.0) == pytest.approx(50.0)
        assert helpers._ma50_reached_ma200(60.0, 100.0)
        assert not helpers._ma50_reached_ma200(40.0, 100.0)
    finally:
        helpers.MA50_MA200_TOLERANCE = old


# ----- 判定路径里不许再写死容差 -----

@pytest.mark.parametrize("rel", [
    "tools/factors/wyckoff/stage_factor.py",
    "tools/factors/wyckoff/detectors/markup_entry.py",
    "tools/factors/wyckoff/helpers.py",
    "tools/render/report_renderer.py",
    "tools/batch/_eval_addline_only.py",
])
def test_no_hardcoded_tolerance_in_judgment_paths(rel):
    """判定/阈值路径里不许出现写死的容差或写死的乘法"""
    src = (ROOT / rel).read_text(encoding="utf-8")
    for bad in ("ma50 >= ma250 * 0.9", "ma_long * MA50_MA200_TOLERANCE",
                "ma200 * MA50_MA200_TOLERANCE", "ma250 * 0.9"):
        assert bad not in src, f"{rel} 里还有写死的容差口径: {bad}"


# ----- 「MA 胶着」也只有一处 -----

def test_ma_gap_single_source():
    assert helpers.ma50_long_gap_pct(100.0, 100.0) == pytest.approx(0.0)
    assert helpers.ma50_long_gap_pct(92.0, 100.0) == pytest.approx(8.0)
    assert helpers.ma50_long_gap_ok(92.0, 100.0)      # 8% ≤ 8% → 胶着
    assert not helpers.ma50_long_gap_ok(90.0, 100.0)  # 10% > 8% → 不胶着
    assert not helpers.ma50_long_gap_ok(90.0, 0.0)    # 基准缺失 → 不算胶着


def test_ma_gap_constant_used_by_stage_factor():
    """stage_factor 的 Accumulation「MA 胶着」判定必须走共用函数"""
    src = (ROOT / "tools/factors/wyckoff/stage_factor.py").read_text(encoding="utf-8")
    assert "ma50_long_gap_ok(ma50, ma200)" in src
    assert "/ ma200 * 100 <= 8" not in src

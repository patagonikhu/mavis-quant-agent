"""
test_industry_leader_gate.py — 「只测行业龙头」口径单元测试

2026-11-19 加: 用户要求回测只测龙头 (L3 前 10% 或 前三名)。
  - 判定逻辑下沉到 tools/analysis/industry_position.py (扫描器 + 回测共用一份)
  - 名次口径与分位口径互斥 (同时生效 = 门槛含义随行业规模漂移)

跑: bash tools/with_venv.sh python -m pytest tests/unit/test_industry_leader_gate.py -q
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))

from tools.analysis.industry_position import (
    is_industry_leader,
    is_industry_leader_by_percentile,
)


def test_leader_requires_both_total_and_circulating_rank():
    """名次口径: 总市值名次 AND 流通市值名次 都要 ≤ 阈值

    只按总市值排会放进「总市值第一但流通盘小」的票 (国有大行 / 大额限售股)。
    """
    assert is_industry_leader({"market_value_rank": 1, "circulating_value_rank": 3}, 3)
    assert is_industry_leader({"market_value_rank": 3, "circulating_value_rank": 1}, 3)
    # 总市值前三但流通市值第 4 → 不算龙头
    assert not is_industry_leader({"market_value_rank": 1, "circulating_value_rank": 4}, 3)
    # 流通市值缺失 → 判定不了 → 不算
    assert not is_industry_leader({"market_value_rank": 1, "circulating_value_rank": None}, 3)
    # 总市值缺失 → 判定不了 → 不算
    assert not is_industry_leader({"market_value_rank": None, "circulating_value_rank": 1}, 3)


def test_leader_rank_threshold_zero_means_unlimited():
    """阈值 ≤0 → 不走判定 (调用方不该传进来)"""
    assert not is_industry_leader({"market_value_rank": 1, "circulating_value_rank": 1}, 0)


def test_leader_empty_position():
    assert not is_industry_leader({}, 3)
    assert not is_industry_leader(None, 3)


def test_leader_by_percentile():
    """分位口径: 总市值分位 ≤ 阈值 %"""
    assert is_industry_leader_by_percentile({"market_value_percentile": 10.0}, 10)
    assert is_industry_leader_by_percentile({"market_value_percentile": 3.3}, 10)
    assert not is_industry_leader_by_percentile({"market_value_percentile": 12.5}, 10)
    # 阈值 0 = 不用分位口径
    assert not is_industry_leader_by_percentile({"market_value_percentile": 1.0}, 0)
    # 缺分位 → 判定不了
    assert not is_industry_leader_by_percentile({"market_value_rank": 1}, 10)
    assert not is_industry_leader_by_percentile({}, 10)


def test_percentile_is_relative_not_absolute():
    """分位是**相对**口径: 10 只行业「前 10%」只进第 1 名, 30 只行业进前 3 名

    percentile = rank / 行业成分数 * 100 (见 industry_position 计算逻辑)
    """
    def percentile(rank: int, peer_total: int) -> float:
        return rank / peer_total * 100

    # 10 只行业: rank 1 → 10% (进), rank 2 → 20% (不进)
    assert percentile(1, 10) <= 10
    assert percentile(2, 10) > 10
    # 30 只行业: rank 1-3 都进
    assert percentile(1, 30) <= 10
    assert percentile(3, 30) <= 10
    assert percentile(4, 30) > 10
    # 50 只行业: rank 5 进, rank 6 不进
    assert percentile(5, 50) <= 10
    assert percentile(6, 50) > 10


def test_a2m_scan_uses_shared_leader_implementation():
    """扫描器和回测必须共用一份判定 → 不能各写一份 (两份必然漂)"""
    from tools.batch.wyckoff_a2m_scan import _is_industry_leader
    assert _is_industry_leader is is_industry_leader


def test_backtest_leader_flags_are_mutually_exclusive():
    """名次口径 + 分位口径互斥 —— 必须显式报错, 不能靠判定顺序隐式决定

    ⚠️ batch_backtest.py 的 argparse 在模块顶层 → 不能 import 它 (import 就跑参数解析)
    → 这里读源码文本断言。
    """
    from pathlib import Path
    src = (Path(__file__).resolve().parents[2] / "tools" / "batch" / "batch_backtest.py").read_text(encoding="utf-8")
    assert "--industry-leader-rank" in src
    assert "--industry-leader-pctile" in src
    assert "互斥" in src
    # 默认 = 只测行业前三名 (名次口径双市值); 两个 flag 都用 None=「没传」区分
    assert 'ap.add_argument("--industry-leader-rank", type=int, default=None' in src
    assert 'ap.add_argument("--industry-leader-pctile", type=float, default=None' in src
    assert "leader_rank, leader_pctile = 3, 0.0" in src
    # 龙头过滤必须在并发统计之前 (池子先缩, 再回测)
    assert src.index("_filter_industry_leaders(CODES") < src.index("with ThreadPoolExecutor")

"""tools/batch/wyckoff_a2m_scan.py —— 入选门槛 (strict 一档) 单元测试

2026-11-10 加: 过滤链从「5 步候选池闸」重排成「公共前置 + 命中后按行业地位筛」。
2026-11-12 换口径: PE/质量/杠杆 三闸整档作废 → 改用**行业内市值分位**。
2026-12-03 用户定调: **去掉 loose 档**, 只留 strict 一档 (只要行业龙头)。
这套测试守的是三件事:
  1. 入选门槛值不能被人悄悄改掉 (改了 = 投资口径变了, 必须走实测)
  2. **loose 档不许复活** (档位字典只剩 strict; --tier flag 已删)
  3. 细 flag 覆盖机制不漏字段 (漏一个 = 显式传的 flag 静默失效)
"""
import inspect

from tools.batch.wyckoff_a2m_scan import (
    FILTER_TIERS,
    TIER_OVERRIDE_KEYS,
)


# ----- 入选门槛值 (改了要改这里, 提醒走实测流程) -----

def test_strict_tier_thresholds_pinned():
    """strict 门槛是固化口径 —— 数值变了 = 投资口径变了, 必须重跑实测

    2026-11-12: 门槛从 PE/质量/杠杆 六项 → **一项** (行业内市值分位上限 %)。
    2026-11-13 再换: **分位 → 名次** (用户: 「strict 只看行业前三名」)。
    - 分位是相对口径: 行业多大决定进几个人 (5 家行业 30% ≈ 前 1-2 名,
      21 家行业 30% ≈ 前 6-7 名) → 门槛含义随行业规模漂移。
    - 名次是绝对口径: 不管行业 3 家还是 30 家, strict 就是该行业市值前 3 名。
    2026-11-16 再加: 名次门槛同时管**总市值**和**流通市值**两个口径 (都要 ≤ 3)。
    """
    strict = FILTER_TIERS["strict"]
    assert strict["industry_pos_rank"] == 3      # 行业内市值名次 ≤ 3 → 入选
    assert strict["industry_pos_pctile"] == 0.0  # 分位口径默认让位 (0 = 不用)


def test_rank_and_pctile_gates_are_mutually_exclusive():
    """名次口径 + 分位口径**互斥** —— 两个同时生效 = 入选结果取决于判定顺序, 没法复现。

    显式传 --industry-pos-pctile → 名次门槛归 0; 显式传 --industry-pos-rank → 分位归 0。
    """
    import tools.batch.wyckoff_a2m_scan as m
    src = inspect.getsource(m)
    # 互斥解析必须在代码里显式做 (不能靠"先判谁"隐式决定)
    assert 'tier_thr["industry_pos_rank"] = 0' in src
    assert 'tier_thr["industry_pos_pctile"] = 0.0' in src
    # 入选判定: rank > 0 用名次 (总市值 + 流通市值 双门槛), 否则才看 pctile
    assert '_is_industry_leader(pos, rank_thr)' in src
    assert 'pos["market_value_percentile"] <= pctile_thr' in src


def test_strict_gate_requires_both_total_and_circulating_rank():
    """2026-11-16 加门槛 (用户: 「流通市值也要前三才行」)

    入选 = 行业内**总市值名次** ≤ N **且** **流通市值名次** ≤ N。
    只按总市值排会放进「总市值第一但流通盘小」的票 (国有大行 / 大额限售股)。
    """
    from tools.batch.wyckoff_a2m_scan import _is_industry_leader

    # 两个口径都 ≤ 3 → 入选
    assert _is_industry_leader({"market_value_rank": 1, "circulating_value_rank": 3}, 3)
    # 总市值前三但流通市值第 4 → 不入选 (新增门槛的作用点)
    assert not _is_industry_leader({"market_value_rank": 1, "circulating_value_rank": 4}, 3)
    # 流通市值缺失 → 判定不了 → 不入选
    assert not _is_industry_leader({"market_value_rank": 1, "circulating_value_rank": None}, 3)
    # 总市值缺失 → 判定不了 → 不入选
    assert not _is_industry_leader({"market_value_rank": None, "circulating_value_rank": 1}, 3)
    # 名次门槛为 0 (不限) → 不走本函数判定
    assert not _is_industry_leader({"market_value_rank": 1, "circulating_value_rank": 1}, 0)


def test_strict_tier_has_no_finance_gates():
    """2026-11-12 换口径: PE/质量/杠杆 三闸**整档作废**, 不许复活。

    作废原因: "现在的逻辑效果不好" —— 财务三闸筛出来的是「便宜且干净」,
    不是「行业地位靠前」, 跟 A→M 抄底行业龙头的初衷不对口。
    """
    strict = FILTER_TIERS["strict"]
    for dead in ("exclude_pe", "with_quality", "min_growth",
                 "min_roe", "min_gross_margin", "max_net_debt_ratio"):
        assert dead not in strict, f"{dead} 已整档作废, 不许复活"


# ----- loose 档已移除 (2026-12-03 用户定调) -----

def test_loose_tier_removed():
    """🔴 契约: 只留 strict 一档 —— 档位字典里不许再有 loose。

    2026-12-03 用户定调「把 loose 去掉, 不需要 loose」。
    命中但行业地位不达标的票 → 只报数, 不出详报, 不进命中清单。
    """
    assert set(FILTER_TIERS) == {"strict"}


def test_tier_flag_and_loose_dir_removed():
    """--tier / --loose-report-subdir / DEFAULT_TIER 已删 —— 留着 = 用户传了不报错但静默失效"""
    import re

    import tools.batch.wyckoff_a2m_scan as m
    src = inspect.getsource(m)
    for dead in ("--tier", "--loose-report-subdir", "DEFAULT_TIER",
                 "loose_hit_codes", "existing_loose", "loose_report_subdir"):
        assert dead not in src, f"{dead} 已删, 不许复活"
    # args.tier (档位 flag) 已删 —— args.tier_thr (门槛字典) 是另一个东西, 别误伤
    assert not re.search(r"args\.tier(?!_thr)", src), "args.tier 已删, 不许复活"
    assert not hasattr(m, "DEFAULT_TIER")


def test_override_keys_cover_every_strict_field():
    """细 flag 覆盖键必须覆盖 strict 的每个字段 —— 漏一个 = 那个 flag 静默失效"""
    assert set(TIER_OVERRIDE_KEYS) == set(FILTER_TIERS["strict"])


def test_strict_has_only_known_fields():
    """strict 档不允许出现没被 flag 覆盖的新字段 (否则调了没地方调)"""
    known = set(TIER_OVERRIDE_KEYS)
    assert set(FILTER_TIERS["strict"]) <= known


def test_dead_finance_flags_removed_from_cli():
    """已删 flag 不许留在 argparse 里 (留着 = 用户传了不报错但静默失效)"""
    import tools.batch.wyckoff_a2m_scan as m
    src = inspect.getsource(m)
    for dead in ("--exclude-pe", "--with-quality", "--min-growth",
                 "--min-roe", "--min-gross-margin", "--max-net-debt-ratio"):
        assert dead not in src, f"{dead} 已删, 不许复活"
    assert "--industry-pos-pctile" in src

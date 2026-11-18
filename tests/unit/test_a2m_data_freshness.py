"""A→M 扫描 —— 数据有效性门槛 + 命中表列口径 (2026-11-18)

三个缺陷 (都是 2026-11-18 跑 /t-wyckoff-a2m 时查出来的):

  1. **退市票混进命中集**: stock_basic 用 list_status="L" 只拉**在市**票
     → 退市票不在建档里 → K 线增量永远拉不到它 → 它的最后一根 K 线**冻结在退市日**
     → 但 V13 只看「该票自己最后一根 K 线 stage == Markup」→ 拿几个月前那根判 A→M
     → 混进命中集 (实测 603056: K 线冻结在 20260120, 名字/财务/行业全缺)。
     修法: 公共前置加第 3 步 `exclude-stale` (落后 > N 个交易日 = 数据陈旧)。

  2. **「转变天数 T-N」列是错的**: trans_idx 是「40 根判定窗口内的位置索引」
     (T-37 = 转折那根在窗口里排第 37 = 距今 2 根), 不是天数。
     读成「37 天前」会把当天最鲜活的信号当成陈年旧闻。
     修法: 列改「转变距今(根)」, 排序改最新在前。

  3. **空段渲染留 3 个连续空行**: 行业地位段无数据时返回的字符串多带一个尾部 "\\n"
     (正常路径走 "\\n".join(lines) 不带) → linter 报「渲染时空行未清理」。
"""
from __future__ import annotations

import argparse

import pandas as pd
import pytest

import tools.batch.wyckoff_a2m_scan as m


# ============================================================
# 1. exclude-stale 数据有效性门槛
# ============================================================

class _FakeResult:
    def __init__(self, df: pd.DataFrame):
        self._df = df

    def fetchdf(self) -> pd.DataFrame:
        return self._df


def _patch_duckdb(monkeypatch, last_dates: dict[str, str], calendar: list[str]):
    """伪造 duckdb.execute: 按 SQL 里有没有 DISTINCT trade_date 区分两次查询"""
    def fake_execute(sql, *a, **kw):
        if "DISTINCT trade_date" in sql:
            return _FakeResult(pd.DataFrame({"trade_date": calendar}))
        return _FakeResult(pd.DataFrame({
            "ts_code": list(last_dates.keys()),
            "last_date": list(last_dates.values()),
        }))

    monkeypatch.setattr(m.duckdb, "execute", fake_execute)


def test_stale_threshold_pinned():
    """门槛 20 个交易日 —— 改了 = 命中集变了, 必须走实测流程

    实测分布 (2026-11-18, 5819 只): 落后 0 天→5573 / 1→3 / 3→1 / 4→2 / 5→1 / 7→1 /
    15→1 / 37→3 / 60+→230 —— 落后 ≤ 15 天 是正常停牌, ≥ 37 是退市, 中间是干净断层。
    """
    assert m.STALE_MAX_DAYS == 20


def test_stale_filter_drops_delisted_stock(monkeypatch):
    """退市票 (最后一根 K 线冻结在退市日) 必须被剔掉"""
    # 全市场最新交易日 20261118, 603056 停在 20260120 (差 200+ 交易日)
    _patch_duckdb(
        monkeypatch,
        last_dates={"603056.SH": "20260120", "600406.SH": "20261118"},
        calendar=["20261118", "20261117", "20261116", "20261113"],
    )
    kept, dropped = m._filter_stale_data(["603056", "600406"])
    assert "603056" not in kept, "退市票 (K线冻结在退市日) 不该进扫描候选池"
    assert "600406" in kept, "正常票被误剔了"
    assert dropped == 1


def test_stale_filter_keeps_short_suspension(monkeypatch):
    """正常停牌 (落后几个交易日) 不该被剔 —— 门槛卡的是退市不是停牌"""
    _patch_duckdb(
        monkeypatch,
        last_dates={"600001.SH": "20261113", "600002.SH": "20261118"},
        calendar=["20261118", "20261117", "20261116", "20261113", "20261112"],
    )
    kept, dropped = m._filter_stale_data(["600001", "600002"])
    assert "600001" in kept, "停牌 3 个交易日的票被误剔了"
    assert dropped == 0


def test_stale_filter_drops_stock_outside_calendar(monkeypatch):
    """最后一根 K 线在日历窗口之外 (长期停牌) → 按陈旧处理"""
    _patch_duckdb(
        monkeypatch,
        last_dates={"600240.SH": "20200102", "600406.SH": "20261118"},
        calendar=["20261118", "20261117", "20261116"],
    )
    kept, dropped = m._filter_stale_data(["600240", "600406"])
    assert "600240" not in kept
    assert dropped == 1


def test_stale_filter_empty_input():
    kept, dropped = m._filter_stale_data([])
    assert kept == [] and dropped == 0


def test_stale_gate_is_public_precondition():
    """exclude-stale 必须是**公共前置** (候选池阶段) —— 放命中后就没意义了

    放候选池的好处: 退市票根本不参与扫描 (省时间), 也进不了命中集。
    """
    import inspect
    src = inspect.getsource(m)
    assert "exclude-stale (公共前置)" in src
    assert 'ap.add_argument("--exclude-stale"' in src
    assert 'ap.add_argument("--include-stale"' in src


# ============================================================
# 2. 命中表第一列口径 (转变距今, 不是转变天数)
# ============================================================

def _make_hit(trans_idx: int, n_bars: int = 40) -> dict:
    stages = ["A"] * (n_bars - 3) + ["M", "M", "M"]
    return {
        "code": "600406",
        "trans_idx": trans_idx,
        "trans_date": "20261116",
        "trans_close": 24.19,
        "last_close": 24.60,
        "trans_stages": stages,
        "pe": 23.8,
        "pe_ttm": 23.6,
    }


def _args() -> argparse.Namespace:
    return argparse.Namespace(lookback=5)


def test_hit_row_shows_bars_since_not_t_index():
    """第一列是「距今几根 K 线」, 不是 T-N 索引"""
    basic = {"600406": ("国电南瑞", "电网自动化设备")}
    row = m._hit_row(_make_hit(37), basic, _args())
    assert "T-" not in row, "旧口径 T-N 索引还在表里 (会被读成天数)"
    assert "2根前" in row, f"没显示距今根数: {row[:80]}"
    assert "国电南瑞" in row and "600406" in row


def test_hit_row_today_transition_shows_dangri():
    """当天刚转 M (trans_idx = 窗口最后一根) → 显示「当日」"""
    basic = {"600406": ("国电南瑞", "电网自动化设备")}
    row = m._hit_row(_make_hit(39), basic, _args())
    assert "当日" in row, f"当天转 M 没显示「当日」: {row[:80]}"


def test_hit_row_bars_since_is_inverse_of_trans_index():
    """trans_idx 越大 = 距今越近 (T-39 = 当天, T-37 = 2 根前)"""
    basic = {"600406": ("国电南瑞", "电网自动化设备")}
    r37 = m._hit_row(_make_hit(37), basic, _args())
    r38 = m._hit_row(_make_hit(38), basic, _args())
    r39 = m._hit_row(_make_hit(39), basic, _args())
    assert "2根前" in r37 and "1根前" in r38 and "当日" in r39


def test_hits_sorted_newest_first():
    """排序: trans_idx 降序 → 「距今根数」升序 → 当天刚启动的排最前"""
    import inspect
    src = inspect.getsource(m)
    assert "hits.sort(key=lambda x: (-x['trans_idx'], x['code']))" in src


def test_header_no_longer_says_turn_days():
    """表头不能叫「转变天数」—— trans_idx 是位置索引, 不是天数"""
    import inspect
    src = inspect.getsource(m)
    assert "转变距今" in src
    assert '"| 转变天数 |' not in src


# ============================================================
# 3. 行业地位空段不留多余空行
# ============================================================

class _EmptyPositionData:
    industry_position = None


def test_industry_position_empty_section_has_no_trailing_newline():
    """空段返回的字符串不能带尾部换行 —— 否则渲染出 3 个连续空行 (linter 报警)"""
    from tools.render.report_renderer import _section_industry_position
    out = _section_industry_position(_EmptyPositionData())
    assert "无行业数据" in out
    assert not out.endswith("\n"), f"空段多带尾部换行 → 3 个连续空行: {out!r}"


def test_industry_position_empty_section_has_no_triple_blank():
    """渲染后不该出现 3 个连续空行"""
    from tools.render.report_renderer import _section_industry_position
    sec = _section_industry_position(_EmptyPositionData())
    # 段内容 + 模板里的 2 个换行 = 2 个空行 (linter 允许 ≤ 3)
    rendered = f"## 🏆 行业地位 (龙头判定)\n{sec}\n\n\n---\n"
    assert "\n\n\n\n" not in rendered, "渲染出 3 个连续空行"

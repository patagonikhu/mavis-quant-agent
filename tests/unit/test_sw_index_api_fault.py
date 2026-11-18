"""申万行业指数同步 —— 接口故障不能误伤「无数据名单」 (2026-11-18)

事故: 2026-11-18 tushare 的 sw_daily 接口整体返空 (批量 + 单拉全 EMPTY/TIMEOUT),
旧逻辑把 514 次失败全记进 no_data 名单 → 30 天冷却 → 空调/冰洗/乳品/白酒 等
132 个行业被误判成「申万没发这个指数」→ cache 永远缺 → 个股报告行业威科夫列全空。

四条修复:
  1. 批量返空 → 探针单拉 1 次判接口死活; 探针也空 → 整段跳过 (不单拉/不写名单)
  2. 单拉失败按 status 分类: EMPTY (接口健康时) = 真无数据; 其余 = 故障, 绝不记名单
  3. 无数据候选延后到循环结束统一提交; 接口不健康时一份都不写
  4. **本地历史交叉验证**: 服务端应答 EMPTY 只说明"这次没给", 只有**本地也没有
     历史 K 线**才能证明申万真没发过。本地有历史还拉空 = 服务端临时故障。
"""
from __future__ import annotations

import pytest

from tools.storage import sync as S
from tools.storage import store as ST


# ============================================================
# 1. 纯函数: _sw_fetch_verdict
# ============================================================

def test_verdict_empty_healthy_is_no_data():
    """接口健康时 EMPTY + 本地无历史 = 申万真没发这个指数 → 该记名单"""
    assert S._sw_fetch_verdict("EMPTY", True) == "NO_DATA"


def test_verdict_empty_unhealthy_is_skip():
    """接口本身不健康时的 EMPTY 不能当证据 → 不记名单"""
    assert S._sw_fetch_verdict("EMPTY", False) == "SKIP"


def test_verdict_empty_with_local_history_is_transient():
    """本地已有历史 K 线 + 服务端 EMPTY = 服务端临时故障 → 不记名单

    ⚠️ 这是「真·无数据」的硬判据: 本地有历史说明以前拉到过, 现在拉不到
    只能是服务端的问题, 记进名单 = 30 天冷却 → 该行业行业威科夫列整列消失。
    """
    assert S._sw_fetch_verdict("EMPTY", True, has_local_kline=True) == "TRANSIENT"


def test_verdict_unhealthy_beats_local_history():
    """接口不健康时, 不管本地有没有历史 → 都不能记名单"""
    assert S._sw_fetch_verdict("EMPTY", False, has_local_kline=True) == "SKIP"


@pytest.mark.parametrize("status", [
    "TIMEOUT", "RATE_LIMITED", "NETWORK_ERROR",
    "PERM_DENIED", "TOKEN_MISSING", "EXCEPTION_ValueError",
])
def test_verdict_fault_statuses_never_no_data(status):
    """故障类 status 一律不记名单 (记了 = 30 天冷却误伤真数据)"""
    assert S._sw_fetch_verdict(status, True) == "FAULT"
    assert S._sw_fetch_verdict(status, False) == "FAULT"
    assert S._sw_fetch_verdict(status, True, has_local_kline=True) == "FAULT"


# ============================================================
# 2. 集成: action_sw_index
# ============================================================

_INDEX_ROWS = [
    {"index_code": "801012.SI", "industry_name": "农林牧渔", "parent_code": "801010.SI",
     "level": "L2"},
    {"index_code": "801013.SI", "industry_name": "化工", "parent_code": "801010.SI",
     "level": "L2"},
    {"index_code": "801014.SI", "industry_name": "钢铁", "parent_code": "801010.SI",
     "level": "L2"},
    {"index_code": "801015.SI", "industry_name": "有色", "parent_code": "801010.SI",
     "level": "L2"},
    {"index_code": "801016.SI", "industry_name": "建材", "parent_code": "801010.SI",
     "level": "L2"},
]
_MEMBER_ROWS = [
    {"l1_code": "801010.SI", "l1_name": "农林牧渔",
     "l2_code": "801012.SI", "l2_name": "农林牧渔",
     "l3_code": "801012.SI", "l3_name": "农林牧渔",
     "ts_code": "000998.SZ", "name": "隆平高科",
     "in_date": "19990101", "out_date": "", "is_new": "N"},
]


@pytest.fixture
def sw_env(tmp_path, monkeypatch):
    """隔离 action_sw_index 的所有副作用 (网络 / 写盘)"""
    hist_dir = tmp_path / "sw_index"
    kline_dir = hist_dir / "kline"
    kline_dir.mkdir(parents=True)
    member_parquet = hist_dir / "industry_member.parquet"

    monkeypatch.setattr(ST, "SW_INDEX_HISTORY_DIR", hist_dir)
    monkeypatch.setattr(ST, "SW_INDEX_KLINE_DIR", kline_dir)
    monkeypatch.setattr(ST, "SW_INDEX_MEMBER_PARQUET", member_parquet)
    monkeypatch.setattr(ST, "migrate_sw_index_kline_to_year", lambda *a, **k: (0, 0))
    monkeypatch.setattr(ST, "_append_records_by_year", lambda *a, **k: 0)

    saved: dict = {}
    monkeypatch.setattr(S, "_sw_meta_load", lambda: {
        "no_data": {}, "history_start": {}, "history_max": {}})
    monkeypatch.setattr(S, "_sw_meta_save", lambda m: saved.setdefault("meta", m))
    monkeypatch.setattr(S, "_refresh_industry_wyckoff_cache", lambda codes: 0)
    monkeypatch.setattr(S, "_sw_index_local_ranges", lambda d: {})
    monkeypatch.setattr(S, "_sw_index_year_files", lambda d: set())

    import tools.storage.sources.tushare as TSRC
    monkeypatch.setattr(TSRC, "get_sw_index", lambda level="L2": (_INDEX_ROWS, "OK"))
    monkeypatch.setattr(TSRC, "get_index_member_all", lambda: (_MEMBER_ROWS, "OK"))
    return saved


def test_batch_empty_and_probe_empty_skips_all_single_pulls(sw_env, monkeypatch):
    """故障 1: 批量空 + 探针也空 → 整段跳过, 不再白烧几百次单拉"""
    calls: list[str] = []

    def fake_sw_daily(ts_code="", **kw):
        calls.append(ts_code or "<batch>")
        return None, "EMPTY"

    import tools.storage.sources.tushare as TSRC
    monkeypatch.setattr(TSRC, "get_sw_daily", fake_sw_daily)

    S.action_sw_index(level="L2")

    # 批量 1 次 + 探针 1 次 = 2 次, 之后不该再有单拉
    assert len(calls) <= 2, f"接口故障时仍在单拉: {calls}"
    assert sw_env["meta"]["no_data"] == {}, "接口故障时不该写无数据名单"


def test_batch_empty_probe_ok_continues_single_pulls(sw_env, monkeypatch):
    """故障 2 (反向): 批量接口单点异常但 ts_code 单拉可用 → 继续拉, 不误判"""
    calls: list[str] = []

    def fake_sw_daily(ts_code="", **kw):
        calls.append(ts_code or "<batch>")
        if not ts_code:
            return None, "EMPTY"                     # 批量接口挂了
        if ts_code == "801012.SI":
            return ([{"ts_code": ts_code, "trade_date": "20261118", "close": 1.0,
                      "pct_change": 0.1}], "OK")     # 探针 → 接口可用
        return None, "EMPTY"                         # 801013: 真无数据

    import tools.storage.sources.tushare as TSRC
    monkeypatch.setattr(TSRC, "get_sw_daily", fake_sw_daily)

    S.action_sw_index(level="L2")

    assert "<batch>" in calls and len(calls) > 2, "批量接口挂了应继续单拉"
    assert "801013.SI" in sw_env["meta"]["no_data"], "接口健康时的 EMPTY 应记入名单"


def test_fault_status_never_enters_no_data(sw_env, monkeypatch):
    """故障 3: 单拉 TIMEOUT → 绝不进名单 (旧逻辑会进)"""
    def fake_sw_daily(ts_code="", **kw):
        if not ts_code:
            return ([{"ts_code": "801012.SI", "trade_date": "20261118", "close": 1.0,
                      "pct_change": 0.1}], "OK")
        return None, "TIMEOUT"

    import tools.storage.sources.tushare as TSRC
    monkeypatch.setattr(TSRC, "get_sw_daily", fake_sw_daily)

    S.action_sw_index(level="L2")

    assert sw_env["meta"]["no_data"] == {}, "TIMEOUT 不该进无数据名单"


def test_fault_streak_aborts_remaining_pulls(sw_env, monkeypatch):
    """故障 4: 连续 N 次故障 → 中止本轮剩余单拉 (不烧几百次请求)

    每个行业最多 2 次请求 (带 start_date 版 + 全量兜底版) → 5 个行业最多 10 次;
    连续 3 次故障后应提前中止。
    """
    calls: list[str] = []

    def fake_sw_daily(ts_code="", **kw):
        calls.append(ts_code or "<batch>")
        if not ts_code:
            return ([{"ts_code": "801012.SI", "trade_date": "20261118", "close": 1.0,
                      "pct_change": 0.1}], "OK")
        return None, "TIMEOUT"

    import tools.storage.sources.tushare as TSRC
    monkeypatch.setattr(TSRC, "get_sw_daily", fake_sw_daily)

    S.action_sw_index(level="L2")

    assert sw_env["meta"]["no_data"] == {}
    n_single = len([c for c in calls if c != "<batch>"])
    assert n_single < 10, f"连续故障后没有中止单拉: {n_single} 次"


def test_empty_committed_when_api_healthy(sw_env, monkeypatch):
    """正向: 接口健康 (批量成功) 时的 EMPTY = 申万真没发 → 该进名单"""
    def fake_sw_daily(ts_code="", **kw):
        if not ts_code:
            return ([{"ts_code": "801012.SI", "trade_date": "20261118", "close": 1.0,
                      "pct_change": 0.1}], "OK")
        return None, "EMPTY"

    import tools.storage.sources.tushare as TSRC
    monkeypatch.setattr(TSRC, "get_sw_daily", fake_sw_daily)

    S.action_sw_index(level="L2")

    assert sw_env["meta"]["no_data"], "接口健康时的 EMPTY 应记入无数据名单"


# ============================================================
# 3. 本地历史交叉验证 (2026-11-18 加)
# ============================================================

def test_empty_with_local_history_not_in_no_data(sw_env, monkeypatch):
    """核心回归: 服务端 EMPTY 但本地有历史 → 不记名单 (服务端临时问题)

    背景: 11-18 事故里 132 个「本地明明有历史」的行业被记进名单 →
    30 天冷却 → 空调/冰洗/乳品/白酒 的行业威科夫列整列消失。
    """
    # 801013 本地有历史 (以前拉到过), 其余行业本地 0 行
    monkeypatch.setattr(S, "_sw_index_local_ranges",
                        lambda d: {"801013.SI": ("20200102", "20261117")})

    def fake_sw_daily(ts_code="", **kw):
        if not ts_code:
            return ([{"ts_code": "801012.SI", "trade_date": "20261118", "close": 1.0,
                      "pct_change": 0.1}], "OK")
        return None, "EMPTY"

    import tools.storage.sources.tushare as TSRC
    monkeypatch.setattr(TSRC, "get_sw_daily", fake_sw_daily)

    S.action_sw_index(level="L2")

    no_data = sw_env["meta"]["no_data"]
    assert "801013.SI" not in no_data, "本地有历史的行业被误记进名单 (30 天冷却会误伤真数据)"
    assert "801014.SI" in no_data, "本地 0 行的行业应记名单 (申万真没发)"


def test_no_data_entry_removed_when_local_data_appears(sw_env, monkeypatch):
    """自愈: 名单里但本地已有数据 → 移出名单 (名单不能比数据还权威)"""
    monkeypatch.setattr(S, "_sw_meta_load", lambda: {
        "no_data": {"801013.SI": "20261101"}, "history_start": {}, "history_max": {}})
    monkeypatch.setattr(S, "_sw_index_local_ranges",
                        lambda d: {"801013.SI": ("20200102", "20261117")})

    def fake_sw_daily(ts_code="", **kw):
        if not ts_code:
            return ([{"ts_code": "801012.SI", "trade_date": "20261118", "close": 1.0,
                      "pct_change": 0.1}], "OK")
        return None, "EMPTY"

    import tools.storage.sources.tushare as TSRC
    monkeypatch.setattr(TSRC, "get_sw_daily", fake_sw_daily)

    S.action_sw_index(level="L2")

    assert "801013.SI" not in sw_env["meta"]["no_data"], "本地已有数据却还留在名单里"

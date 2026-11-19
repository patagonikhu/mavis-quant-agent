"""
test_moneyflow_paging.py — moneyflow 自动分页单元测试

背景 (2026-11-19): tushare moneyflow 单次服务端硬上限 6000 行, 超出部分
**静默截断且不报错**。实测 2026-11 全市场 5580 只 → 余量只剩 420 只。
所以 get_moneyflow_by_date 必须自己翻页, 否则未来静默丢数据。

跑: bash tools/with_venv.sh python -m pytest tests/unit/test_moneyflow_paging.py -q
"""
import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))

from tools.storage.sources import tushare as T


def _row(i):
    return {"ts_code": f"{i:06d}.SZ", "trade_date": "20261118", "net_mf_amount": float(i)}


def _fake_call(pages):
    """pages: list[list[dict]] —— 每次 _safe_call 返回 pages[0], 然后 pop"""
    calls = []

    def fake(api_name, **kwargs):
        calls.append(kwargs)
        if not pages:
            return None, "EMPTY"
        return pages.pop(0), "OK"

    return fake, calls


def test_single_page_no_extra_call(monkeypatch):
    """不足一页 → 只调 1 次, 不翻页"""
    fake, calls = _fake_call([[_row(i) for i in range(100)]])
    monkeypatch.setattr(T, "_safe_call", fake)
    rows, status = T.get_moneyflow_by_date("20261118")
    assert status == "OK"
    assert len(rows) == 100
    assert len(calls) == 1
    assert calls[0]["limit"] == 6000
    assert calls[0]["offset"] == 0


def test_exactly_one_page_triggers_paging(monkeypatch):
    """正好返回 page_size 行 → 判定可能被截断, 继续翻页"""
    fake, calls = _fake_call([
        [_row(i) for i in range(6000)],   # 第一页塞满 → 触发翻页
        [_row(i) for i in range(100)],    # 第二页不足 → 结束
    ])
    monkeypatch.setattr(T, "_safe_call", fake)
    rows, status = T.get_moneyflow_by_date("20261118")
    assert len(rows) == 6100
    assert len(calls) == 2
    assert calls[1]["offset"] == 6000


def test_paging_terminates_when_page_empty(monkeypatch):
    """翻到空页 → 停 (offset 超范围服务端返 0 行)"""
    fake, calls = _fake_call([
        [_row(i) for i in range(6000)],
        [],                                 # offset=6000 超出范围 → 0 行
    ])
    monkeypatch.setattr(T, "_safe_call", fake)
    rows, status = T.get_moneyflow_by_date("20261118")
    assert len(rows) == 6000
    assert len(calls) == 2


def test_small_page_size_for_testing(monkeypatch):
    """page_size 可调 → 分页逻辑能自测"""
    fake, calls = _fake_call([
        [_row(i) for i in range(10)],
        [_row(i) for i in range(10)],
        [_row(i) for i in range(3)],
    ])
    monkeypatch.setattr(T, "_safe_call", fake)
    rows, status = T.get_moneyflow_by_date("20261118", page_size=10)
    assert len(rows) == 23
    assert len(calls) == 3
    assert [c["offset"] for c in calls] == [0, 10, 20]


def test_all_empty_returns_empty_status(monkeypatch):
    fake, calls = _fake_call([[]])
    monkeypatch.setattr(T, "_safe_call", fake)
    rows, status = T.get_moneyflow_by_date("20261118")
    assert rows is None
    assert status == "OK"      # 第一页返回空 list, status 是 OK


def test_fields_are_12_columns(monkeypatch):
    """请求字段固定 12 列, 不能少不能多"""
    fake, calls = _fake_call([[_row(1)]])
    monkeypatch.setattr(T, "_safe_call", fake)
    T.get_moneyflow_by_date("20261118")
    fields = calls[0]["fields"].split(",")
    assert len(fields) == 12
    assert fields[0] == "ts_code"
    assert "net_mf_amount" in fields and "net_mf_vol" in fields

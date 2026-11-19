"""
test_moneyflow_history.py — 个股资金流本地缓存单元测试

2026-11-19 加: 用户拍板重建 moneyflow 数据源 (推翻 2026-10-28 整档删除 fflow 定案)
  - 落盘 data/history/moneyflow/{YYYYQN}.parquet (12 列)
  - done 进度塞 parquet metadata (跟 stk_factor 同模式)

跑: bash tools/with_venv.sh python -m pytest tests/unit/test_moneyflow_history.py -q
"""
import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))

from tools.storage.caches import moneyflow_history as mf


def _row(code, date, net=1000.0):
    return {
        "ts_code": code, "trade_date": date,
        "net_mf_amount": net, "net_mf_vol": 100,
        "buy_sm_amount": 10.0, "sell_sm_amount": 20.0,
        "buy_md_amount": 30.0, "sell_md_amount": 40.0,
        "buy_lg_amount": 50.0, "sell_lg_amount": 60.0,
        "buy_elg_amount": 70.0, "sell_elg_amount": 80.0,
    }


@pytest.fixture(autouse=True)
def _isolated_dir(tmp_path, monkeypatch):
    """测试不碰真实 data/history/moneyflow"""
    monkeypatch.setattr(mf, "MONEYFLOW_DIR", tmp_path)


def test_fields_schema_is_12_columns():
    fields = mf.MONEYFLOW_FIELDS.split(",")
    assert len(fields) == 12
    assert "ts_code" in fields and "trade_date" in fields
    assert "net_mf_amount" in fields and "net_mf_vol" in fields
    # 四档买卖额都要在 (小单/中单/大单/特大单)
    for tier in ("sm", "md", "lg", "elg"):
        assert f"buy_{tier}_amount" in fields
        assert f"sell_{tier}_amount" in fields


def test_quarter_of():
    assert mf._quarter_of("20211101") == "2021Q4"
    assert mf._quarter_of("20220115") == "2022Q1"
    assert mf._quarter_of("20260630") == "2026Q2"


def test_write_and_read_done_dates():
    rows = [_row("002371.SZ", "20211101"), _row("600519.SH", "20211101")]
    out = mf.write_moneyflow_quarter("2021Q4", rows, ["20211101"])
    assert out is not None and out.exists()
    assert mf.read_quarter_done_dates("2021Q4") == {"20211101"}
    assert mf.read_all_done_dates() == {"20211101"}


def test_write_is_append_semantics():
    """第二次写同一季度 → 数据累加, 不能把第一次的覆盖掉"""
    mf.write_moneyflow_quarter("2021Q4", [_row("002371.SZ", "20211101")], ["20211101"])
    mf.write_moneyflow_quarter("2021Q4", [_row("600519.SH", "20211102")], ["20211101", "20211102"])
    df = mf.read_all_moneyflow()
    assert len(df) == 2
    assert set(df["ts_code"]) == {"002371.SZ", "600519.SH"}
    assert mf.read_quarter_done_dates("2021Q4") == {"20211101", "20211102"}


def test_write_same_day_twice_dedupes():
    """同一天同票重复写 → 去重 (keep last), 不产生重复行"""
    mf.write_moneyflow_quarter("2021Q4", [_row("002371.SZ", "20211101", net=100.0)], ["20211101"])
    mf.write_moneyflow_quarter("2021Q4", [_row("002371.SZ", "20211101", net=200.0)], ["20211101"])
    df = mf.read_all_moneyflow()
    assert len(df) == 1
    assert df.iloc[0]["net_mf_amount"] == 200.0


def test_write_empty_returns_none():
    assert mf.write_moneyflow_quarter("2021Q4", [], ["20211101"]) is None


def test_read_rows_count_by_date():
    mf.write_moneyflow_quarter("2021Q4", [
        _row("002371.SZ", "20211101"), _row("600519.SH", "20211101"),
        _row("002371.SZ", "20211102"),
    ], ["20211101", "20211102"])
    counts = mf.read_rows_count_by_date()
    assert counts["20211101"] == 2
    assert counts["20211102"] == 1


def test_missing_columns_filled_with_none():
    """上游少给字段 → 补 None, 不能抛异常"""
    mf.write_moneyflow_quarter("2021Q4", [
        {"ts_code": "002371.SZ", "trade_date": "20211101", "net_mf_amount": 5.0},
    ], ["20211101"])
    df = mf.read_all_moneyflow()
    assert len(df) == 1
    assert df.iloc[0]["net_mf_amount"] == 5.0
    assert df.iloc[0]["buy_lg_amount"] is None


def test_read_on_empty_dir():
    assert mf.read_all_done_dates() == set()
    assert mf.read_rows_count_by_date() == {}
    assert mf.read_all_moneyflow().empty

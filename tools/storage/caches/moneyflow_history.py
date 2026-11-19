"""
tools/storage/caches/moneyflow_history.py — 个股资金流 (moneyflow) 本地缓存

2026-11-19 加 (用户拍板重建, 推翻 2026-10-28 "整档删除 fflow" 定案):
  理由 = 用户要「看历史上某一天某只股票 fflow 流入流出多少」→ tushare moneyflow
  接口实测可用 (数据从 2010 年起, 2015 起字段完整), 项目 token 是 5000 积分档
  (接口只要 2000 积分), 1 次 REST call 拉全市场一天。

跟其他 parquet cache 平行, 同样的 parquet metadata 模式:
  moneyflow → data/history/moneyflow/{YYYYQN}.parquet
  done 进度塞进 parquet schema.metadata, key=b'done_dates', JSON-encoded

对外接口:
  MONEYFLOW_FIELDS         → 12 列 schema 常量
  write_moneyflow_quarter(quarter, rows, done_dates=None)  → 落盘
  read_quarter_done_dates(quarter)        → 单季 done dates (set)
  read_all_done_dates()                  → 跨季 union
"""
from __future__ import annotations

import json
from pathlib import Path

import pyarrow as pa
import pyarrow.parquet as pq

from ..store import MONEYFLOW_DIR

# 12 列: 净流入 + 四档买卖额 (去掉 8 个 vol 字段 —— 金额够用, 省 1/3 体积)
#   sm=小单(<5万) / md=中单(5-20万) / lg=大单(20-100万) / elg=特大单(>=100万)
# ⚠️ net_mf_* 是**主动买卖单**净值 (基于 L2), 不是把四档买卖额相减 (tushare 官方说明)
MONEYFLOW_FIELDS = (
    "ts_code,trade_date,"
    "net_mf_amount,net_mf_vol,"
    "buy_sm_amount,sell_sm_amount,"
    "buy_md_amount,sell_md_amount,"
    "buy_lg_amount,sell_lg_amount,"
    "buy_elg_amount,sell_elg_amount"
).rstrip(",")

# parquet metadata key (bytes)
_META_DONE_DATES = b"done_dates"


def _quarter_of(date_str: str) -> str:
    """YYYYMMDD → YYYYQN (1-3=Q1, 4-6=Q2, 7-9=Q3, 10-12=Q4)"""
    y, m = int(date_str[:4]), int(date_str[4:6])
    q = (m - 1) // 3 + 1
    return f"{y}Q{q}"


def write_moneyflow_quarter(quarter: str, rows: list[dict],
                             done_dates: list[str] | None = None) -> Path | None:
    """单季 moneyflow 落盘 (done 进度塞 parquet metadata)

    Args:
        quarter: '2026Q2' 格式
        rows: [{ts_code, trade_date, ...12 字段}, ...]
        done_dates: 当季已完成的 trade_date (YYYYMMDD). None=不写 metadata
    Returns: 写入路径 (空 rows 返 None)
    """
    import pandas as pd
    if not rows:
        return None
    out = MONEYFLOW_DIR / f"{quarter}.parquet"
    new_df = pd.DataFrame(rows)
    for col in MONEYFLOW_FIELDS.split(","):
        if col not in new_df.columns:
            new_df[col] = None
    new_df = new_df[MONEYFLOW_FIELDS.split(",")]
    # 合并旧数据 (append 语义, 防覆盖丢历史)
    if out.exists():
        try:
            old_df = pd.read_parquet(out)
            for col in new_df.columns:
                if col not in old_df.columns:
                    old_df[col] = None
            old_df = old_df[MONEYFLOW_FIELDS.split(",")]
            new_df = pd.concat([old_df, new_df], ignore_index=True)
        except Exception:
            pass
    new_df = new_df.drop_duplicates(subset=["ts_code", "trade_date"], keep="last")

    MONEYFLOW_DIR.mkdir(parents=True, exist_ok=True)
    table = pa.Table.from_pandas(new_df, preserve_index=False)
    meta = dict(table.schema.metadata or {})
    if done_dates is not None:
        meta[_META_DONE_DATES] = json.dumps(sorted(set(done_dates))).encode("utf-8")
    table = table.replace_schema_metadata(meta)
    pq.write_table(table, out, compression="zstd")
    return out


def read_quarter_done_dates(quarter: str) -> set[str]:
    """单季已完成的 trade_date (从 parquet metadata 读)"""
    out = MONEYFLOW_DIR / f"{quarter}.parquet"
    if not out.exists():
        return set()
    try:
        meta = pq.read_schema(out).metadata or {}
        raw = meta.get(_META_DONE_DATES)
        if not raw:
            return set()
        return set(json.loads(raw.decode("utf-8")))
    except Exception:
        return set()


def read_all_done_dates() -> set[str]:
    """全部季度 done dates union"""
    done: set[str] = set()
    for f in sorted(MONEYFLOW_DIR.glob("*.parquet")):
        quarter = f.stem
        done |= read_quarter_done_dates(quarter)
    return done


def read_all_moneyflow() -> "object":
    """读全部季度 moneyflow → pandas.DataFrame (ts_code, trade_date, ...)"""
    import pandas as pd
    files = sorted(MONEYFLOW_DIR.glob("*.parquet"))
    if not files:
        return pd.DataFrame(columns=MONEYFLOW_FIELDS.split(","))
    return pd.concat([pd.read_parquet(f) for f in files], ignore_index=True)


def read_rows_count_by_date() -> dict[str, int]:
    """每个 trade_date 本地实际有多少行 (判断「半拉」用, 仿 stk_factor_history)

    背景: tushare 某天可能只发一部分市场 → 该日标 done 后永远补不上,
    所以 sync 侧要比对基准行数, 明显偏少就**不标 done**, 下次重拉。
    """
    import duckdb
    if not MONEYFLOW_DIR.exists() or not list(MONEYFLOW_DIR.glob("*.parquet")):
        return {}
    try:
        rows = duckdb.execute(
            f"""
            SELECT trade_date, COUNT(*) AS n
            FROM read_parquet('{MONEYFLOW_DIR}/*.parquet')
            GROUP BY trade_date
            """
        ).fetchall()
    except Exception:
        return {}
    return {str(d): int(n) for d, n in rows}

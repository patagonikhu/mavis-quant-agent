#!/usr/bin/env python
"""
late_session_screener.py — 尾盘选股「8 条规则」的唯一实现

业务: 主板尾盘进场、次日早盘冲高离场 (隔夜差价)
  规则来源 = 用户 2026-12-02 给的筛选条件:
    1. 主板 (沪深主板, 排除创业板/科创板/北交所)
    2. 当日涨幅 3~5%
    3. 近 20 个交易日有过涨停 (主板 10%)
    4. 量比 > 1
    5. 换手率 5~10%
    6. 总市值 50~200 亿
    7. 当日价格全天在均价线上方
    8. 回踩均价线时入场 (回测用「收在均价线附近但不破」近似)

⚠️ 本模块 = **纯计算**: 0 网络、0 parquet 读取、0 数据库。
   输入是一个标准 DataFrame, 输出是筛选后的候选 + 每条规则的明细。
   回测 (tools/batch/late_session_backtest.py) 与实盘 (tools/storage/late_session_scan.py)
   **共用这一份实现** —— 这是回测能代表实盘的前提。

标准输入列 (回测/实盘都填成这套):
    ts_code, name, price, previous_close,
    traded_volume_share, traded_amount_yuan,
    volume_ratio, turnover_rate, total_market_value_yi, recent_limit_up_pct
"""
from __future__ import annotations

import pandas as pd

# ---- 规则阈值 (单一事实源) ----
SCREEN_RULES: dict[str, float] = {
    "涨幅下限_pct": 3.0,
    "涨幅上限_pct": 5.0,
    "近20交易日涨停阈值_pct": 9.8,
    "量比下限": 1.0,
    "换手率下限_pct": 5.0,
    "换手率上限_pct": 10.0,
    "总市值下限_亿": 50.0,
    "总市值上限_亿": 200.0,
    "回踩均价线上限_比": 1.02,   # 价格/当日均价 上限 (回踩 = 贴近但不破)
    "均价线上方时间占比下限": 0.85,  # 多少比例的 K 线收盘价在累计均价之上
}

# 沪深主板代码前缀 (排除 300/301 创业板, 688/689 科创板, 8xx/920 北交所)
MAIN_BOARD_PREFIXES: tuple[str, ...] = (
    "600", "601", "603", "605",   # 沪市主板
    "000", "001", "002", "003",   # 深市主板 (原中小板已并入)
)

# 标准输入列
REQUIRED_COLUMNS: tuple[str, ...] = (
    "ts_code", "name", "price", "previous_close",
    "traded_volume_share", "traded_amount_yuan",
    "volume_ratio", "turnover_rate", "total_market_value_yi", "recent_limit_up_pct",
)


def is_main_board(ts_code: str) -> bool:
    """是否沪深主板"""
    code = str(ts_code).split(".")[0]
    return code.startswith(MAIN_BOARD_PREFIXES)


def compute_average_price(traded_amount_yuan: float, traded_volume_share: float) -> float:
    """当日均价 (VWAP) = 成交额 / 成交量

    ⚠️ 两个数必须同单位: 成交额(元) ÷ 成交量(股)
    """
    if not traded_volume_share or traded_volume_share <= 0:
        return 0.0
    return traded_amount_yuan / traded_volume_share


def evaluate_rules(frame: pd.DataFrame) -> pd.DataFrame:
    """给每只票算派生指标 + 逐条规则是否通过 (不过滤, 只打标)"""
    df = frame.copy()
    for col in REQUIRED_COLUMNS:
        if col not in df.columns:
            raise ValueError(f"缺少必需列: {col}")

    df["change_pct"] = (df["price"] / df["previous_close"] - 1) * 100
    df["average_price"] = [
        compute_average_price(a, v)
        for a, v in zip(df["traded_amount_yuan"], df["traded_volume_share"])
    ]
    df["price_to_average"] = df["price"] / df["average_price"].replace(0, pd.NA)
    df["is_main_board"] = df["ts_code"].map(is_main_board)

    rules = SCREEN_RULES
    df["rule_main_board"] = df["is_main_board"]
    df["rule_change_range"] = df["change_pct"].between(
        rules["涨幅下限_pct"], rules["涨幅上限_pct"])
    df["rule_recent_limit_up"] = df["recent_limit_up_pct"] >= rules["近20交易日涨停阈值_pct"]
    df["rule_volume_ratio"] = df["volume_ratio"] > rules["量比下限"]
    df["rule_turnover_range"] = df["turnover_rate"].between(
        rules["换手率下限_pct"], rules["换手率上限_pct"])
    df["rule_market_value_range"] = df["total_market_value_yi"].between(
        rules["总市值下限_亿"], rules["总市值上限_亿"])
    # 「全天在均价线上方」: 有分钟轨迹时用**逐根验证** (收盘价在累计均价之上的 K 线占比),
    # 没轨迹时退回「现价 > 当日均价」的近似 (盘中只能知道当前时点)。
    if "above_average_price_ratio" in df.columns:
        ratio = df["above_average_price_ratio"].fillna(1.0)
        df["rule_above_average_price"] = ratio >= rules["均价线上方时间占比下限"]
    else:
        df["rule_above_average_price"] = df["price_to_average"] >= 1.0
    df["rule_touch_average_price"] = df["price_to_average"].between(
        1.0, rules["回踩均价线上限_比"])

    rule_columns = [
        "rule_main_board", "rule_change_range", "rule_recent_limit_up",
        "rule_volume_ratio", "rule_turnover_range", "rule_market_value_range",
        "rule_above_average_price", "rule_touch_average_price",
    ]
    df["passed_screened"] = df[rule_columns].all(axis=1)
    df["failed_rules"] = df.apply(_collect_failed_rules, axis=1)
    return df


def _collect_failed_rules(row: pd.Series) -> str:
    """没过的那条规则 (中文, 给人看)"""
    labels = {
        "rule_main_board": "非主板",
        "rule_change_range": "涨幅不在3~5%",
        "rule_recent_limit_up": "近20日无涨停",
        "rule_volume_ratio": "量比≤1",
        "rule_turnover_range": "换手率不在5~10%",
        "rule_market_value_range": "市值不在50~200亿",
        "rule_above_average_price": "跌破均价线",
        "rule_touch_average_price": "未回踩均价线",
    }
    failed = [text for key, text in labels.items() if not bool(row[key])]
    return ",".join(failed)


def screen_candidates(frame: pd.DataFrame) -> pd.DataFrame:
    """筛出满足全部规则的候选 (按涨幅降序)"""
    evaluated = evaluate_rules(frame)
    picked = evaluated[evaluated["passed_screened"]].copy()
    return picked.sort_values("change_pct", ascending=False).reset_index(drop=True)

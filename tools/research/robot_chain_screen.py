"""
robot_chain_screen.py — 机器人产业链「启动前」筛选器

为什么需要这个脚本
------------------
本项目原有的「十倍股启动特征」研究 (handbook/lessons/06-tenbagger-launch.md) 用
申万二级行业做 peer set (每个 16~46 家)。这套切法在新能源赛道成立, 因为申万
三级行业恰好切在「环节」上 (电池化学品 / 锂电池 / 硅料硅片 / 逆变器 ...)。

但在机器人赛道失效: 申万「机器人」三级行业全市场只有 3 只成分股
(绿的谐波 / 埃斯顿 / 雷赛智能), 用它排名等于「rank 1 of 3」, 没有区分度。

所以这里改用**手工定义的 9 个环节 peer set** (每个 7~16 家), 对标新能源的
「环节内竞争集合」语义。peer set 成员靠名称关键词 + 环节语义确定, 不是申万分类。

口径
----
- peer set 分档: 环节内市值分位 → T1 = 前 25%, T2 = 25~60%, T3 = 后 40%
- 十倍股: 全历史「低点 → 峰」≥ 10x
- 环节行情窗口: 2024-01-02 → 2026-12-01 (机器人行情起点)
- 起点市值: 低点日之后第一个可得的 stk_factor 市值 (stk_factor 数据自 2022-01-04 起;
  低点早于该日的用 2022-01-04 的值代替, 这批全是 2020-2022 老底)

数据源
------
全部本地 parquet, 0 网络。

产出
----
docs/research/robot_chain_pool_{数据日}.csv        — 67 只池全字段
docs/research/robot_chain_screen_{数据日}.md      — 筛选报告

用法
----
    bash tools/with_venv.sh python -m tools.research.robot_chain_screen
"""
from __future__ import annotations

import os
import sys
from datetime import datetime
from pathlib import Path

_PROJECT = Path(__file__).resolve().parent.parent.parent
sys.path.insert(0, str(_PROJECT))
os.chdir(_PROJECT)

import duckdb
import pandas as pd

# ============================================================
# 常量
# ============================================================

DATA_DATE = "20261201"          # 最新完整交易日
ROBOT_CYCLE_START = "20240102"  # 机器人行情窗口起点

# 9 个环节 peer set —— 名称关键词匹配, 人工维护 (每加一个环节要同步更新本文件)
# 注意: 这些名单是「环节内真正会竞争的公司」, 不是申万分类, 也不是完整概念股名单
SEGMENT_PEER_SETS: dict[str, str] = {
    "谐波减速器": (
        r"绿的谐波|斯菱智驱|昊志机电|中大力德|双环传动|秦川机床|丰立智能|"
        r"新时达|龙溪股份|兆威机电|绿的谐波"
    ),
    "RV与行星减速器及关节模组": (
        r"双环传动|中大力德|埃斯顿|汇川技术|拓斯达|丰立智能|斯菱智驱|绿的谐波|"
        r"新时达|雷赛智能|鸣志电器|步科股份|埃夫特|新松"
    ),
    "滚柱丝杠与直线执行器": (
        r"贝斯特|恒立液压|五洲新春|北特科技|秦川机床|捷昌驱动|鼎智科技|瑞迪智驱|"
        r"新坐标|长盛轴承|恒锋工具|震裕科技|豪能股份|双林股份|绿的谐波"
    ),
    "无框力矩与伺服电机": (
        r"雷赛智能|步科股份|鸣志电器|卧龙电驱|昊志机电|禾川科技|伟创电气|"
        r"正弦电气|汇川技术|拓邦股份|和而泰|微光股份|英威腾|信捷电气|大洋电机|双林股份"
    ),
    "空心杯与灵巧手微型传动": (
        r"鸣志电器|拓邦股份|兆威机电|雷赛智能|鼎智科技|德福科技|江苏雷利|"
        r"长盛轴承|兆丰股份|震裕科技"
    ),
    "力与触觉传感器": (
        r"柯力传感|东华测试|安培龙|宇立仪器|奥比中光|凌云光|虹软科技|"
        r"苏试试验|申昊科技|汉威科技|四方光电"
    ),
    "执行器总成Tier1": (
        r"三花智控|拓普集团|汇川技术|埃斯顿|绿的谐波|拓斯达|双环传动|鸣志电器|"
        r"信捷电气|昊志机电|恒立液压|北特科技|五洲新春"
    ),
    "3D视觉与激光雷达": (
        r"奥比中光|凌云光|虹软科技|达实智能|光庭信息|中科创达|万集科技"
    ),
    "精密传动轴承与齿轮": (
        r"长盛轴承|五洲新春|国机精工|华中数控|恒锋工具|新坐标|秦川机床|双环传动|"
        r"襄阳轴承|南方精工|龙溪股份|人本股份|光洋股份|恒润股份|远东传动"
    ),
}

# 「启动前」筛选阈值 —— 依据 handbook/lessons/06-tenbagger-launch.md 的十倍股启动画像
#   市值: 启动时中位 27.6 亿, 70% 分位 < 100 亿
#   深跌: 启动时距 MA250 中位 -40%
#   环节档位: 新能源十倍股 87% 起步于环节内后 40%
SCREEN_THRESHOLDS = {
    "总市值上限_亿": 100.0,        # 闸 A
    "距MA250上限_pct": -25.0,      # 闸 B
    "环节中位涨幅上限_pct": 20.0,  # 闸 C
    "环节市值分位下限": 60.0,      # 闸 D (T3)
    "排除PE扣非下限": 25.0,        # 排除: 估值已无空间
    "排除已兑现_扣非ROE": 15.0,    # 排除: 业绩已在爆发 (= 启动后)
    "排除已兑现_扣非同比": 50.0,
}


# ============================================================
# 数据读取
# ============================================================

def load_peer_pool() -> pd.DataFrame:
    """机器人产业链 67 只池 (9 个环节 peer set 的并集) + 申万行业归属"""
    connection = duckdb.connect()
    stock_basic = connection.execute(
        "SELECT ts_code, name FROM read_parquet('data/history/stock_basic/*.parquet')"
    ).df()
    industry = connection.execute(
        "SELECT ts_code, l1_name, l2_name, l3_name "
        "FROM read_parquet('data/history/sw_index/industry_member.parquet')"
    ).df().drop_duplicates("ts_code")

    pool = stock_basic.merge(industry, on="ts_code", how="left")
    for segment, pattern in SEGMENT_PEER_SETS.items():
        pool[segment] = pool["name"].str.contains(pattern, regex=True, na=False)
    segment_columns = list(SEGMENT_PEER_SETS.keys())
    pool["属于机器人链"] = pool[segment_columns].any(axis=1)
    return pool[pool["属于机器人链"]].copy()


def load_price_and_turning_point(connection: duckdb.Connection) -> pd.DataFrame:
    """全历史低点日 + 低点→后峰幅度 + 机器人行情窗口涨幅 + MA250 偏离 + 距 52 周高"""
    query = f"""
    WITH kline AS (
      SELECT ts_code, trade_date, close,
        MIN(close) OVER (PARTITION BY ts_code ORDER BY trade_date
              ROWS BETWEEN UNBOUNDED PRECEDING AND CURRENT ROW) AS running_low
      FROM read_parquet('data/history/daily/*.parquet')
    ),
    low_point AS (
      -- 低点日 = 首次触及全历史最低收盘价的那一天
      -- (不能用 ARG_MIN(running_low): 并列时取值不确定, 会随执行顺序漂移)
      SELECT k.ts_code, MIN(k.trade_date) AS low_date, p.low_price
      FROM kline k
      JOIN (SELECT ts_code, MIN(close) AS low_price FROM kline GROUP BY ts_code) p
        ON p.ts_code = k.ts_code
      WHERE k.close = p.low_price
      GROUP BY k.ts_code, p.low_price
    ),
    peak AS (
      -- 峰值必须发生在低点【之后】: 只取 trade_date >= low_date 的最高收盘价
      -- (若用全历史 MAX(close), 会对「高点在前、低点在后」的下跌股反向计算出虚假十倍股;
      --  市场级实测: 无序口径 694 只 vs 前视口径 310 只 = handbook/06 的口径)
      SELECT l.ts_code, MAX(k.close) AS peak_price,
             ARG_MAX(k.trade_date, k.close) AS peak_date
      FROM low_point l JOIN kline k ON k.ts_code = l.ts_code AND k.trade_date >= l.low_date
      GROUP BY l.ts_code
    ),
    turning AS (
      SELECT l.ts_code, l.low_date, l.low_price, p.peak_price, p.peak_date,
             p.peak_price / l.low_price AS low_to_peak_multiple
      FROM low_point l JOIN peak p ON p.ts_code = l.ts_code
    ),
    window_return AS (
      SELECT ts_code,
             ARG_MAX(close, trade_date) FILTER (WHERE trade_date <= '{ROBOT_CYCLE_START}') AS cycle_start_price,
             ARG_MAX(close, trade_date) FILTER (WHERE trade_date >= '{DATA_DATE}') AS cycle_end_price
      FROM kline GROUP BY ts_code
    ),
    ma250 AS (
      SELECT ts_code, trade_date, close,
             AVG(close) OVER (PARTITION BY ts_code ORDER BY trade_date
                   ROWS BETWEEN 249 PRECEDING AND CURRENT ROW) AS ma250
      FROM kline
    ),
    latest AS (
      SELECT ts_code, trade_date, close, ma250,
             MAX(close) OVER (PARTITION BY ts_code ORDER BY trade_date
                   ROWS BETWEEN 249 PRECEDING AND CURRENT ROW) AS high_52week
      FROM ma250
    )
    SELECT t.ts_code, t.low_date, t.low_price, t.peak_price, t.peak_date, t.low_to_peak_multiple,
           w.cycle_start_price, w.cycle_end_price,
           (w.cycle_end_price / w.cycle_start_price - 1) * 100 AS cycle_return_pct,
           l.close AS latest_price, l.ma250, l.high_52week,
           (l.close / l.ma250 - 1) * 100 AS deviation_ma250_pct,
           (l.close / l.high_52week - 1) * 100 AS deviation_high_52week_pct
    FROM turning t
    JOIN window_return w ON w.ts_code = t.ts_code
    JOIN latest l ON l.ts_code = t.ts_code AND l.trade_date = '{DATA_DATE}'
    """
    return connection.execute(query).df()


def load_market_cap_and_valuation(connection: duckdb.Connection) -> pd.DataFrame:
    """市值 + PE(TTM) (stk_factor 原生) + PE(TTM 扣非) (本地财报自算)"""
    market_cap = connection.execute(
        f"SELECT ts_code, total_mv / 10000 AS market_cap_yi, pe, pe_ttm "
        f"FROM read_parquet('data/history/stk_factor/*.parquet') "
        f"WHERE trade_date = '{DATA_DATE}'"
    ).df()
    return market_cap


def load_finance_metrics(connection: duckdb.Connection) -> pd.DataFrame:
    """财报 20260930 累计口径: 毛利率 / ROE / 扣非ROE / 营收同比 / 扣非同比 / TTM 扣非"""
    query = """
    WITH fin AS (
      SELECT * FROM read_parquet('data/history/financials/*.parquet', union_by_name = true)
      WHERE fetch_status = 'ok'
    ),
    finance_metrics AS (
      SELECT ts_code,
             MAX(CASE WHEN end_date = '20260930' THEN grossprofit_margin END) AS gross_margin,
             MAX(CASE WHEN end_date = '20260930' THEN roe END) AS roe,
             MAX(CASE WHEN end_date = '20260930' THEN roe_dt END) AS roe_deducted,
             MAX(CASE WHEN end_date = '20260930' THEN tr_yoy END) AS revenue_yoy,
             MAX(CASE WHEN end_date = '20260930' THEN dt_netprofit_yoy END) AS deducted_yoy,
             MAX(CASE WHEN end_date = '20260930' THEN profit_dedt END) AS deducted_2026q3,
             MAX(CASE WHEN end_date = '20251231' THEN profit_dedt END) AS deducted_2025fy,
             MAX(CASE WHEN end_date = '20250930' THEN profit_dedt END) AS deducted_2025q3,
             MAX(CASE WHEN end_date = '20260930' THEN turn_days END) AS inventory_days,
             MAX(CASE WHEN end_date = '20260930' THEN fa_turn END) AS fixed_asset_turn
      FROM fin GROUP BY ts_code
    )
    SELECT ts_code, gross_margin, roe, roe_deducted, revenue_yoy, deducted_yoy,
           (deducted_2025fy + deducted_2026q3 - deducted_2025q3) / 100000000 AS deducted_ttm_yi,
           inventory_days, fixed_asset_turn
    FROM finance_metrics
    """
    return connection.execute(query).df()


def load_turning_point_market_cap(connection: duckdb.Connection, low_dates: pd.DataFrame) -> pd.DataFrame:
    """低点日之后的第一个可得市值 (stk_factor 自 2022-01-04 起)"""
    connection.register("turning_point", low_dates[["ts_code", "low_date"]])
    query = """
    WITH matched AS (
      SELECT s.ts_code,
             MIN(STRPTIME(f.trade_date, '%Y%m%d')::DATE) AS market_cap_date
      FROM turning_point s
      LEFT JOIN read_parquet('data/history/stk_factor/*.parquet') f
        ON f.ts_code = s.ts_code
       AND STRPTIME(f.trade_date, '%Y%m%d')::DATE >= STRPTIME(s.low_date, '%Y%m%d')::DATE
       AND STRPTIME(f.trade_date, '%Y%m%d')::DATE
           <= GREATEST(STRPTIME(s.low_date, '%Y%m%d')::DATE + INTERVAL 40 DAY, DATE '2022-01-04')
      GROUP BY 1
    )
    SELECT m.ts_code, f.total_mv / 10000 AS market_cap_at_low_yi
    FROM matched m
    JOIN read_parquet('data/history/stk_factor/*.parquet') f
      ON f.ts_code = m.ts_code
     AND STRPTIME(f.trade_date, '%Y%m%d')::DATE = m.market_cap_date
    """
    return connection.execute(query).df()


# ============================================================
# 分档与筛选
# ============================================================

def assign_tier(percentile: float) -> str:
    """环节内市值分位 → 档位 (T1 前 25% / T2 25~60% / T3 后 40%)"""
    if pd.isna(percentile):
        return "—"
    if percentile <= 25:
        return "T1"
    if percentile <= 60:
        return "T2"
    return "T3"


def build_segment_ranks(pool: pd.DataFrame) -> pd.DataFrame:
    """每个环节内的市值排名 + 分位 (起点 / 现在)"""
    records = []
    for segment in SEGMENT_PEER_SETS:
        members = pool[pool[segment]]
        if len(members) == 0:
            continue
        rank_now = members["market_cap_yi"].rank(ascending=False, method="min")
        rank_low = members["market_cap_at_low_yi"].rank(ascending=False, method="min")
        for index, member in members.iterrows():
            records.append({
                "ts_code": member["ts_code"],
                "name": member["name"],
                "环节": segment,
                "环节内排名_现在": rank_now.loc[index],
                "环节内排名_起点": rank_low.loc[index],
                "环节内家数": len(members),
            })
    return pd.DataFrame(records)


def compute_segment_cycle_return(pool: pd.DataFrame) -> pd.DataFrame:
    """每个环节 2024-01-02 → 数据日 的中位涨幅 (判断环节是否已被炒)"""
    rows = []
    for segment in SEGMENT_PEER_SETS:
        members = pool[pool[segment]]
        if len(members) == 0:
            continue
        rows.append({
            "环节": segment,
            "环节家数": len(members),
            "环节等权涨幅_pct": members["cycle_return_pct"].mean(),
            "环节中位涨幅_pct": members["cycle_return_pct"].median(),
        })
    return pd.DataFrame(rows)


def screen_pre_launch(pool: pd.DataFrame, segment_returns: pd.DataFrame) -> pd.DataFrame:
    """「启动前」筛选: 4 道硬闸 + 2 条排除项"""
    merged = pool.merge(segment_returns[["环节", "环节中位涨幅_pct"]], on="环节", how="left")
    merged["PE扣非"] = (merged["market_cap_yi"] / merged["deducted_ttm_yi"]).round(1)

    def passes(row) -> bool:
        if pd.isna(row["market_cap_yi"]) or pd.isna(row["deviation_ma250_pct"]):
            return False
        if row["market_cap_yi"] >= SCREEN_THRESHOLDS["总市值上限_亿"]:
            return False
        if row["deviation_ma250_pct"] > SCREEN_THRESHOLDS["距MA250上限_pct"]:
            return False
        if pd.notna(row["环节中位涨幅_pct"]) and row["环节中位涨幅_pct"] >= SCREEN_THRESHOLDS["环节中位涨幅上限_pct"]:
            return False
        if pd.notna(row["环节市值分位_现在"]) and row["环节市值分位_现在"] <= SCREEN_THRESHOLDS["环节市值分位下限"]:
            return False
        return True

    def excluded(row) -> str:
        reasons = []
        pe_deducted = row.get("PE扣非")
        # 只有「正 PE 且偏低」才排除 (太便宜没想象空间); 负 PE = 亏损, 不在此闸排除
        if pd.notna(pe_deducted) and 0 < pe_deducted < SCREEN_THRESHOLDS["排除PE扣非下限"]:
            reasons.append("PE扣非<25")
        if (pd.notna(row.get("roe_deducted")) and row["roe_deducted"] > SCREEN_THRESHOLDS["排除已兑现_扣非ROE"]
                and pd.notna(row.get("deducted_yoy")) and row["deducted_yoy"] > SCREEN_THRESHOLDS["排除已兑现_扣非同比"]):
            reasons.append("业绩已兑现")
        return ",".join(reasons)

    merged["通过闸门"] = merged.apply(passes, axis=1)
    merged["排除原因"] = merged.apply(excluded, axis=1)
    merged["入选"] = merged["通过闸门"] & (merged["排除原因"] == "")
    return merged


# ============================================================
# 主流程
# ============================================================

def run() -> dict:
    connection = duckdb.connect()
    connection.execute("SET memory_limit='6GB'")

    print("加载机器人链池 ...")
    pool = load_peer_pool()
    print(f"  池内 {len(pool)} 只")

    print("加载价格与拐点 ...")
    prices = load_price_and_turning_point(connection)
    pool = pool.merge(prices, on="ts_code", how="left")

    print("加载市值与估值 ...")
    pool = pool.merge(load_market_cap_and_valuation(connection), on="ts_code", how="left")

    print("加载财报指标 ...")
    pool = pool.merge(load_finance_metrics(connection), on="ts_code", how="left")

    print("计算起点市值 ...")
    pool = pool.merge(
        load_turning_point_market_cap(connection, pool), on="ts_code", how="left"
    )

    print("计算环节行情 ...")
    # 环节涨幅必须用「一票一行」的干净 pool, 否则重复计入会拉偏均值/中位
    segment_returns = compute_segment_cycle_return(pool)

    print("计算环节排名 ...")
    segment_ranks = build_segment_ranks(pool)

    print("执行启动前筛选 ...")
    # 长表: 一票可出现在多个环节 (代表它在多个竞争集合里都有位置)
    long_table = pool.merge(segment_ranks, on=["ts_code", "name"], how="inner")
    long_table["环节市值分位_现在"] = (
        long_table["环节内排名_现在"] / long_table["环节内家数"] * 100).round(1)
    long_table["环节市值分位_起点"] = (
        long_table["环节内排名_起点"] / long_table["环节内家数"] * 100).round(1)
    long_table["现在档位"] = long_table["环节市值分位_现在"].apply(assign_tier)
    long_table["起点档位"] = long_table["环节市值分位_起点"].apply(assign_tier)
    long_table = screen_pre_launch(long_table, segment_returns)

    # 输出
    output_dir = _PROJECT / "docs" / "research"
    output_dir.mkdir(parents=True, exist_ok=True)
    csv_path = output_dir / f"robot_chain_pool_{DATA_DATE}.csv"
    long_table.to_csv(csv_path, index=False)

    md_path = output_dir / f"robot_chain_screen_{DATA_DATE}.md"
    write_report(md_path, long_table, segment_returns, pool)

    selected = long_table[long_table["入选"]]
    print(f"\n完成: {len(pool)} 只池 / {len(long_table)} 个环节对")
    print(f"  通过筛选: {selected['name'].nunique()} 只 / {len(selected)} 个环节对")
    print(f"  → {csv_path}")
    print(f"  → {md_path}")
    return {
        "pool_size": len(pool),
        "pairs": len(long_table),
        "selected_stocks": int(selected["name"].nunique()),
        "csv": str(csv_path),
        "md": str(md_path),
    }


def write_report(md_path: Path, long_table: pd.DataFrame,
                 segment_returns: pd.DataFrame, pool: pd.DataFrame) -> None:
    """写 markdown 报告"""
    selected = long_table[long_table["入选"]].copy()
    ten_baggers = long_table[long_table["low_to_peak_multiple"] >= 10].copy()

    lines = [
        "# 机器人产业链「启动前」筛选",
        "",
        f"> 生成: {datetime.now().strftime('%Y-%m-%d %H:%M')} | 数据日: {DATA_DATE}",
        f"> 池: {pool['name'].nunique()} 只 × {len(SEGMENT_PEER_SETS)} 个环节 peer set | 数据源: 本地 parquet, 0 网络",
        "",
        "## 口径说明",
        "",
        "| 项 | 口径 |",
        "|---|---|",
        "| peer set | 手工定义 9 个环节 (名称关键词匹配), **不用申万分类** —— 申万「机器人」三级行业全市场只有 3 只, 无区分度 |",
        "| 分档 | 环节内市值分位: T1 = 前 25%, T2 = 25~60%, T3 = 后 40% |",
        "| 十倍股 | 全历史「低点→**后**峰」≥ 10x —— 峰值只取低点日之后 (与 handbook/06 市场级 310 只同口径) |",
        f"| 环节行情窗口 | {ROBOT_CYCLE_START} → {DATA_DATE} |",
        "| 起点市值 | 低点日之后第一个可得 stk_factor 市值 (数据自 2022-01-04 起) |",
        "",
        "## 筛选闸门",
        "",
        "| 闸 | 阈值 | 依据 |",
        "|---|---|---|",
        f"| A 市值 | 总市值 < {SCREEN_THRESHOLDS['总市值上限_亿']:.0f} 亿 | handbook/06: 70% 十倍股启动时 <100 亿 |",
        f"| B 深跌 | 距 MA250 < {SCREEN_THRESHOLDS['距MA250上限_pct']:.0f}% | handbook/06: 启动时中位 -40% |",
        f"| C 环节未炒 | 环节中位涨幅 < {SCREEN_THRESHOLDS['环节中位涨幅上限_pct']:.0f}% | 本轮结论: 已启动环节赔率差 |",
        f"| D 环节档位 | 环节内市值分位 > {SCREEN_THRESHOLDS['环节市值分位下限']:.0f}% (T3) | 新能源十倍股 87% 起步于 T3 |",
        f"| 排除 1 | PE(TTM扣非) < {SCREEN_THRESHOLDS['排除PE扣非下限']:.0f} | 估值已无空间 |",
        f"| 排除 2 | 扣非ROE > {SCREEN_THRESHOLDS['排除已兑现_扣非ROE']:.0f}% 且 扣非同比 > {SCREEN_THRESHOLDS['排除已兑现_扣非同比']:.0f}% | 业绩已在爆发 = 启动后 |",
        "",
        "## 环节行情 (2024-01-02 → 数据日)",
        "",
        "| 环节 | 家数 | 等权涨幅 | 中位涨幅 | 状态 |",
        "|---|---|---|---|---|",
    ]
    for _, row in segment_returns.sort_values("环节中位涨幅_pct", ascending=False).iterrows():
        status = "已充分" if row["环节中位涨幅_pct"] >= 40 else ("已启动" if row["环节中位涨幅_pct"] >= 20 else "**未启动**")
        lines.append(f"| {row['环节']} | {row['环节家数']} | {row['环节等权涨幅_pct']:+.1f}% | "
                     f"{row['环节中位涨幅_pct']:+.1f}% | {status} |")

    lines += [
        "",
        "## 入选名单 (启动前)",
        "",
    ]
    if len(selected) == 0:
        lines.append("_当前无标的通过全部闸门。_")
    else:
        lines += [
            "| 代码 | 名称 | 环节 | 现在档位 | 市值(亿) | 距MA250 | PE扣非 | 毛利率 | ROE扣非 | 营收同比 | 扣非同比 | 低点→峰 | 环节中位涨幅 |",
            "|---|---|---|---|---|---|---|---|---|---|---|---|---|",
        ]
        for _, row in selected.sort_values("market_cap_yi").iterrows():
            lines.append(
                f"| {row['ts_code'].split('.')[0]} | {row['name']} | {row['环节']} | {row['现在档位']} | "
                f"{row['market_cap_yi']:.0f} | {row['deviation_ma250_pct']:+.1f}% | {row['PE扣非']} | "
                f"{row['gross_margin']:.1f}% | {row['roe_deducted']:.2f}% | {row['revenue_yoy']:+.1f}% | "
                f"{row['deducted_yoy']:+.1f}% | {row['low_to_peak_multiple']:.1f}x | {row['环节中位涨幅_pct']:+.1f}% |"
            )

    lines += [
        "",
        "## 全池明细 (按市值)",
        "",
        "| 代码 | 名称 | 申万三级 | 环节 | 现在档位 | 起点档位 | 市值(亿) | PE(TTM) | PE扣非 | 毛利率 | ROE扣非 | 营收同比 | 扣非同比 | 距MA250 | 距52周高 | 低点→峰 | 2024起涨幅 |",
        "|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|",
    ]
    display = long_table.drop_duplicates(["ts_code", "环节"]).sort_values("market_cap_yi")
    for _, row in display.iterrows():
        lines.append(
            f"| {row['ts_code'].split('.')[0]} | {row['name']} | {row['l3_name']} | {row['环节']} | "
            f"{row['现在档位']} | {row['起点档位']} | {row['market_cap_yi']:.0f} | {row['pe_ttm']:.1f} | "
            f"{row['PE扣非']} | {row['gross_margin']:.1f}% | {row['roe_deducted']:.2f}% | "
            f"{row['revenue_yoy']:+.1f}% | {row['deducted_yoy']:+.1f}% | {row['deviation_ma250_pct']:+.1f}% | "
            f"{row['deviation_high_52week_pct']:+.1f}% | {row['low_to_peak_multiple']:.1f}x | "
            f"{row['cycle_return_pct']:+.1f}% |"
        )

    lines += [
        "",
        "## 十倍股 (全历史低点→后峰 ≥10x) 的起点档位",
        "",
        "| 名称 | 环节 | 低点日 | 峰值日 | 起点市值 | 起点档位 | 现在市值 | 现在档位 | 幅度 |",
        "|---|---|---|---|---|---|---|---|---|",
    ]
    for _, row in ten_baggers.sort_values("low_to_peak_multiple", ascending=False).iterrows():
        lines.append(
            f"| {row['name']} | {row['环节']} | {row['low_date']} | {row['peak_date']} | "
            f"{row['market_cap_at_low_yi']:.0f}亿 | "
            f"{row['起点档位']} | {row['market_cap_yi']:.0f}亿 | {row['现在档位']} | "
            f"{row['low_to_peak_multiple']:.1f}x |"
        )

    lines += [
        "",
        "---",
        "",
        "⚠️ **「机器人收入占比」无法本地验证** —— 本地 financials 是 fina_indicator 全市场口径, 无分部数据。",
        "入选后需人工核对: ①最新公告/调研纪要的机器人业务收入 ②定点/订单公告 ③2026H1 分部披露。",
        "",
    ]
    md_path.write_text("\n".join(lines), encoding="utf-8")


if __name__ == "__main__":
    run()

#!/usr/bin/env python
"""
tools/research/sw_sector_pe.py — 申万 L2 / L3 板块「PE 是否合理」体检

一次性研究脚本 (0 网络, 只读本地 parquet)。回答:
  1. 申万指数自带的 PE (sw_daily.pe) 能不能直接当板块估值用?
  2. 各 L2 / L3 的 PE 处于**自身历史**什么分位?
  3. PE 便宜的板块, 盈利质量 (扣非 ROE) 配不配得上? (低 PE 陷阱筛)
  4. 自算 PE(TTM 扣非) 跟申万自带 PE 差多少? (亏损股拖累量)

口径 (跟项目一致):
  - PE(TTM 扣非) = Σ总市值 / Σ扣非净利(TTM) —— 不用 pe (上年报) 不用 pe_ttm
  - 扣非 TTM = FY2025 + 2026Q3 累计 - 2025Q3 累计
  - 扣非 ROE = Σ扣非净利(TTM) / Σ净资产(20260930)
  - 市值日 = **最近一个完整 stk_factor 交易日** (半拉日会让板块市值缩一半 → 必须挑)

运行:
    bash tools/with_venv.sh python -m tools.research.sw_sector_pe
"""
from __future__ import annotations

import sys
from datetime import datetime
from pathlib import Path

import duckdb
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

# ---- 判定阈值 (单一事实源) ----
PE_HIST_PCTILE_MAX = 30.0      # PE 处于自身历史前 30% 分位 (= 历史便宜区)
PE_ABS_MAX = 40.0              # PE 绝对值上限 (超过就不算"合理")
LOSS_RATIO_MAX = 0.30          # 亏损成分股占比上限 (太多 → 自带 PE 失真)
PE_GAP_MAX = 0.35              # 自带 PE 相对自算 PE 的偏离上限
PE_HIST_MIN_DAYS = 250         # PE 历史分位最少要 250 个交易日 (≈1年) 才算
ROE_PCTILE_MIN = 40.0          # 扣非 ROE 的层级内分位下限 (质量达标线)
FIN_PERIOD = "20260930"        # 财报期次


def find_complete_market_cap_date(con: duckdb.Connection) -> str:
    """最近一个「完整」的 stk_factor 交易日 (覆盖数 ≥ 峰值 90%)

    ⚠️ 半拉日 (当天只同步到一半股票) 会让板块市值缩一半 → 板块 PE 虚高。
    """
    df = con.execute("""
        SELECT trade_date, COUNT(*) n
        FROM read_parquet('data/history/stk_factor/*.parquet')
        GROUP BY 1 ORDER BY 1 DESC LIMIT 40
    """).df()
    peak = int(df["n"].max())
    ok = df[df["n"] >= peak * 0.9]
    return str(ok.iloc[0]["trade_date"])


def load_membership(con: duckdb.Connection) -> pd.DataFrame:
    """成分表 → (行业代码, 行业名, 层级, 个股) 长表"""
    return con.execute("""
        SELECT l3_code AS industry_code, l3_name AS industry_name, 'L3' AS level, ts_code
        FROM read_parquet('data/history/sw_index/industry_member.parquet')
        WHERE l3_code IS NOT NULL
        UNION ALL
        SELECT l2_code, l2_name, 'L2', ts_code
        FROM read_parquet('data/history/sw_index/industry_member.parquet')
        WHERE l2_code IS NOT NULL
    """).df()


def load_index_pe(con: duckdb.Connection) -> pd.DataFrame:
    """申万指数自带 PE: 各行业**自己最后交易日**的 pe + 自身历史分位 (2021 起, 同一窗口)"""
    return con.execute("""
        WITH k AS (
          SELECT ts_code, trade_date, pe
          FROM read_parquet('data/history/sw_index/kline/*.parquet')
          WHERE pe IS NOT NULL AND pe > 0 AND trade_date >= '20210101'
        ),
        last_row AS (
          SELECT ts_code, MAX(trade_date) AS last_date FROM k GROUP BY ts_code
        ),
        hist AS (
          SELECT ts_code,
                 MIN(pe) AS pe_min, MEDIAN(pe) AS pe_median, MAX(pe) AS pe_max,
                 COUNT(*) AS pe_days
          FROM k GROUP BY ts_code
        ),
        latest AS (
          SELECT k.ts_code, k.trade_date, k.pe
          FROM k JOIN last_row l ON l.ts_code = k.ts_code AND l.last_date = k.trade_date
        ),
        pct AS (
          SELECT k.ts_code,
                 SUM(CASE WHEN k.pe <= l.pe THEN 1 ELSE 0 END) * 1.0 / COUNT(*) * 100 AS pe_pctile
          FROM k JOIN latest l ON l.ts_code = k.ts_code
          GROUP BY k.ts_code
        )
        SELECT latest.ts_code, latest.trade_date AS pe_date, latest.pe AS pe_index,
               hist.pe_min, hist.pe_median, hist.pe_max, hist.pe_days,
               CASE WHEN hist.pe_days >= {min_days} THEN pct.pe_pctile END AS pe_pctile
        FROM latest JOIN hist ON hist.ts_code = latest.ts_code
                     JOIN pct  ON pct.ts_code  = latest.ts_code
    """.format(min_days=PE_HIST_MIN_DAYS)).df()


def load_stock_metrics(con: duckdb.Connection, mv_date: str) -> pd.DataFrame:
    """个股: 总市值(亿) + 扣非净利 TTM(亿) + 净资产(亿) + 是否亏损"""
    return con.execute(f"""
        WITH mv AS (
          SELECT ts_code, total_mv / 10000 AS market_cap_yi
          FROM read_parquet('data/history/stk_factor/*.parquet')
          WHERE trade_date = '{mv_date}' AND total_mv IS NOT NULL AND total_mv > 0
        ),
        fin AS (
          SELECT * FROM read_parquet('data/history/financials/*.parquet', union_by_name = true)
          WHERE fetch_status = 'ok'
        ),
        profit AS (
          SELECT ts_code,
                 MAX(CASE WHEN end_date = '{FIN_PERIOD}' THEN profit_dedt END) AS dedt_2026q3,
                 MAX(CASE WHEN end_date = '20251231' THEN profit_dedt END) AS dedt_2025fy,
                 MAX(CASE WHEN end_date = '20250930' THEN profit_dedt END) AS dedt_2025q3,
                 MAX(CASE WHEN end_date = '{FIN_PERIOD}' THEN bps END) AS bps
          FROM fin GROUP BY ts_code
        ),
        px AS (
          SELECT ts_code, close FROM read_parquet('data/history/daily/*.parquet')
          WHERE trade_date = '{mv_date}'
        )
        SELECT mv.ts_code, mv.market_cap_yi,
               (p.dedt_2025fy + p.dedt_2026q3 - p.dedt_2025q3) / 100000000 AS deducted_ttm_yi,
               -- 净资产 = 每股净资产(bps) × 总股本; 总股本 = 总市值 / 收盘价
               --   总市值(亿) / 收盘价 = 总股本(亿股) → 净资产(亿) = bps × 总股本(亿股)
               p.bps * mv.market_cap_yi / px.close AS equity_yi
        FROM mv JOIN profit p ON p.ts_code = mv.ts_code
                LEFT JOIN px ON px.ts_code = mv.ts_code
    """).df()


def aggregate_sectors(membership: pd.DataFrame, stocks: pd.DataFrame,
                      index_pe: pd.DataFrame) -> pd.DataFrame:
    """成分股 → 板块级聚合"""
    m = membership.merge(stocks, on="ts_code", how="inner")
    g = m.groupby(["level", "industry_code", "industry_name"]).agg(
        成分股数=("ts_code", "nunique"),
        总市值_亿=("market_cap_yi", "sum"),
        扣非TTM_亿=("deducted_ttm_yi", "sum"),
        净资产_亿=("equity_yi", "sum"),
        亏损股数=("deducted_ttm_yi", lambda s: int((s < 0).sum())),
    ).reset_index()

    g["亏损股占比"] = g["亏损股数"] / g["成分股数"]
    g["PE自算扣非TTM"] = g["总市值_亿"] / g["扣非TTM_亿"]
    g["扣非ROE_pct"] = g["扣非TTM_亿"] / g["净资产_亿"] * 100

    g = g.merge(index_pe, left_on="industry_code", right_on="ts_code", how="left")
    g["PE自带偏离"] = (g["pe_index"] - g["PE自算扣非TTM"]) / g["PE自算扣非TTM"] * 100

    # 板块内相对位置 (同层级内排名)
    g["PE自算_层级内分位"] = g.groupby("level")["PE自算扣非TTM"].rank(pct=True) * 100
    g["ROE_层级内分位"] = g.groupby("level")["扣非ROE_pct"].rank(pct=True) * 100
    return g


def judge(row: pd.Series) -> tuple[str, str, str]:
    """合理性判定 → (估值判定, 质量判定, 理由)

    估值判定 = PE 本身便不便宜 (历史分位 + 绝对值 + 口径不失真)
    质量判定 = 盈利质量配不配得上 (扣非 ROE 在同层级里的位置)
    ⚠️ 两档**分开看**: 低 PE + 低 ROE = 价值陷阱 (最典型是证券/保险/地产)
    """
    reasons = []
    pe_hist = row.get("pe_pctile")
    pe_self = row.get("PE自算扣非TTM")
    roe = row.get("扣非ROE_pct")
    roe_pctile = row.get("ROE_层级内分位")
    loss_ratio = row.get("亏损股占比")
    gap = row.get("PE自带偏离")

    if pd.isna(pe_self) or pe_self <= 0:
        return ("❌ 不适用", "—", "TTM 扣非为负 → PE 无意义")
    if pd.isna(roe):
        return ("❌ 不适用", "—", "净资产缺失")

    if loss_ratio > LOSS_RATIO_MAX:
        reasons.append(f"亏损股占比 {loss_ratio:.0%} 偏高 → 自带 PE 失真")
    if pd.notna(gap) and abs(gap) > PE_GAP_MAX * 100:
        reasons.append(f"自带 PE 与自算 PE 偏离 {gap:+.0f}% → 口径不一致")
    if pd.isna(pe_hist):
        reasons.append("无 PE 历史 (指数新/停更) → 无法定位历史分位")
    elif pe_hist > PE_HIST_PCTILE_MAX:
        reasons.append(f"PE 处于自身历史 {pe_hist:.0f}% 分位 (不便宜)")
    if pe_self > PE_ABS_MAX:
        reasons.append(f"PE {pe_self:.0f}x 绝对值偏高")

    blocking = [r for r in reasons if "偏高" in r or "偏离" in r or "不便宜" in r]
    verdict = "❌ 不合理" if blocking else "✅ 合理"

    if pd.notna(roe_pctile) and roe > 0:
        quality = "✅ 质量达标" if roe_pctile >= ROE_PCTILE_MIN else "⚠️ 质量偏弱"
    else:
        quality = "⚠️ 质量偏弱"
    reasons.append(f"扣非 ROE {roe:.1f}% (层级内 {roe_pctile:.0f}% 分位)")

    return (verdict, quality, "; ".join(reasons))


def write_report(md_path: Path, g: pd.DataFrame, mv_date: str,
                market_pe: float | None = None) -> None:
    g = g.copy()
    judged = g.apply(lambda r: judge(r), axis=1)
    g["判定标签"] = judged.apply(lambda x: x[0])
    g["质量判定"] = judged.apply(lambda x: x[1])
    g["判定理由"] = judged.apply(lambda x: x[2])

    lines = [
        "# 申万 L2 / L3 板块 PE 合理性体检",
        "",
        f"> 生成: {datetime.now().strftime('%Y-%m-%d %H:%M')} | 市值日 {mv_date} | 财报期次 {FIN_PERIOD}",
        "> 数据源: 本地 parquet, 0 网络",
        "",
        "## 口径说明",
        "",
        "| 项 | 口径 |",
        "|---|---|",
        "| 自算 PE | Σ总市值 / Σ扣非净利(TTM) —— 跟项目「PE = 市值/TTM 净利」同口径 |",
        "| 扣非 TTM | FY2025 + 2026Q3 累计 - 2025Q3 累计 |",
        f"| PE 历史分位 | 申万指数自带 pe, 2021 起 |",
        "| 合理性判据 | PE 历史分位 ≤30% + PE 绝对值 ≤40 + 亏损股占比 ≤30% + 自带 PE 与自算 PE 偏离 ≤35% |",
        "",
    ]
    if market_pe:
        lines.append(f"**全市场基准 PE(TTM扣非) = {market_pe:.1f}x**")
        lines.append("")
    lines += [
        "## 总体",
        "",
        "| 层级 | 板块数 | PE(TTM扣非) 中位 | 扣非ROE 中位 | ✅ 合理 | ❌ 不合理 | ❌ 不适用 |",
        "|---|---|---|---|---|---|---|",
    ]
    for lvl in ["L2", "L3"]:
        sub = g[g["level"] == lvl]
        if sub.empty:
            continue
        lines.append(
            f"| {lvl} | {len(sub)} | {sub['PE自算扣非TTM'].median():.1f}x | "
            f"{sub['扣非ROE_pct'].median():.1f}% | "
            f"{(sub['判定标签'] == '✅ 合理').sum()} | "
            f"{(sub['判定标签'] == '❌ 不合理').sum()} | "
            f"{(sub['判定标签'] == '❌ 不适用').sum()} |"
        )

    for lvl in ["L2", "L3"]:
        sub = g[g["level"] == lvl].sort_values("PE自算扣非TTM")
        if sub.empty:
            continue
        lines += [
            "",
            f"## {lvl} 明细 (按自算 PE 从低到高)",
            "",
            "| 行业 | 代码 | 成分股 | PE自算 | PE自带 | 自带历史分位 | 偏离 | 扣非ROE | ROE层级分位 | 亏损股占比 | 估值 | 质量 |",
            "|---|---|---|---|---|---|---|---|---|---|---|---|",
        ]
        for _, r in sub.iterrows():
            pe_hist = "—" if pd.isna(r["pe_pctile"]) else f"{r['pe_pctile']:.0f}%"
            pe_idx = "—" if pd.isna(r["pe_index"]) else f"{r['pe_index']:.1f}"
            gap = "—" if pd.isna(r["PE自带偏离"]) else f"{r['PE自带偏离']:+.0f}%"
            pe_self = "—" if pd.isna(r["PE自算扣非TTM"]) else f"{r['PE自算扣非TTM']:.1f}x"
            roe_pct = "—" if pd.isna(r["ROE_层级内分位"]) else f"{r['ROE_层级内分位']:.0f}%"
            lines.append(
                f"| {r['industry_name']} | {r['industry_code'].replace('.SI', '')} | "
                f"{r['成分股数']} | {pe_self} | {pe_idx} | {pe_hist} | {gap} | "
                f"{r['扣非ROE_pct']:.1f}% | {roe_pct} | {r['亏损股占比']:.0%} | "
                f"{r['判定标签']} | {r['质量判定']} |"
            )

    md_path.parent.mkdir(parents=True, exist_ok=True)
    md_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return g


def main() -> int:
    con = duckdb.connect()
    mv_date = find_complete_market_cap_date(con)
    print(f"=== 申万 L2/L3 板块 PE 体检 | 市值日 {mv_date} ===")

    print("加载成分表 ...")
    membership = load_membership(con)
    print("加载指数 PE 历史 ...")
    index_pe = load_index_pe(con)
    print("加载个股财务 ...")
    stocks = load_stock_metrics(con, mv_date)
    print("聚合板块 ...")
    g = aggregate_sectors(membership, stocks, index_pe)

    out_md = Path("docs/research/sw_sector_pe.md")
    out_csv = Path("docs/research/sw_sector_pe.csv")
    mv_sum = float(stocks["market_cap_yi"].sum())
    dedt_sum = float(stocks["deducted_ttm_yi"].sum())
    market_pe = mv_sum / dedt_sum if dedt_sum > 0 else None
    g2 = write_report(out_md, g, mv_date, market_pe)
    out_csv.parent.mkdir(parents=True, exist_ok=True)
    g2.to_csv(out_csv, index=False)

    gap = g2["PE自带偏离"].dropna()
    print(f"\n完成: {len(g2)} 个板块 (L2 {len(g2[g2['level'] == 'L2'])} / L3 {len(g2[g2['level'] == 'L3'])})")
    print(f"  全市场基准 PE(TTM扣非) = {market_pe:.1f}x")
    print(f"  申万自带 PE vs 自算 PE: 中位偏离 {gap.median():+.1f}%, |偏离|>35% 的有 {(gap.abs() > 35).sum()} 个")

    ok = (g2["判定标签"] == "✅ 合理")
    print(f"\n完成: {len(g2)} 个板块 (L2 {len(g2[g2['level'] == 'L2'])} / L3 {len(g2[g2['level'] == 'L3'])})")
    print(f"  ✅ 估值合理 {int(ok.sum())} 个")
    for lvl in ["L2", "L3"]:
        sub = g2[(g2["level"] == lvl) & ok].sort_values("PE自算扣非TTM")
        print(f"\n  --- {lvl} 估值合理 ({len(sub)}) ---")
        for _, r in sub.iterrows():
            ph = "—" if pd.isna(r["pe_pctile"]) else f"{r['pe_pctile']:.0f}%"
            rp = "—" if pd.isna(r["ROE_层级内分位"]) else f"{r['ROE_层级内分位']:.0f}%"
            print(f"    {r['industry_name']:16s} {r['industry_code']:11s} "
                  f"PE {r['PE自算扣非TTM']:6.1f}x  历史分位 {ph:>5s}  "
                  f"扣非ROE {r['扣非ROE_pct']:6.2f}% (层级 {rp:>4s})  "
                  f"亏损股 {r['亏损股占比']:.0%}  {r['质量判定']}")
    print(f"\n  → {out_md}")
    print(f"  → {out_csv}")
    return 0


if __name__ == "__main__":
    sys.exit(main())

"""
blowout 历史回测: 对每个历史季报跑 3 rule OR, 模拟当季发布后的实际交易结果.

2026-09-23 加: 验证 blowout rule 在历史的胜率/收益.
2026-11-19 改 (用户拍板): 交易口径统一为「止盈 + 止损 双边」——
  信号日 = 季报期后第一个交易日, 次日开盘入场, 持有 ≤N 个交易日内
  盘中触及 +止盈% 止盈 / -止损% 止损 / 都没触及则到期收盘平仓;
  胜率 = 实际盈亏 > 0 的比例。⛔ 不用「N 天后收盘价」当收益 (拿不到盘中路径)。

用法:
    bash tools/with_venv.sh python -m tools.batch.backtest_blowout
        # 默认: 2021Q2-2026Q2, 持有 20 天, 止盈 5% / 止损 3%, 写入 docs/blowout-backtest.md

    ... --hold-days 60         # 改持有期
    ... --target 8 --stop 5    # 改止盈止损
    ... --rev-yoy 25 --np-yoy 50   # 用旧阈值
    ... --start 2023Q1 --end 2025Q4  # 自定义区间
"""
import sys
from pathlib import Path
from datetime import datetime

sys.path.insert(0, '.')

import duckdb
import pandas as pd


def compute_blowout_mask(fin_q: pd.DataFrame,
                         rev_growth_th: float, np_growth_th: float,
                         gm_tol: float, np_jump_th: float, np_surge_floor: float,
                         np_floor: float = 0.0) -> pd.Series:
    """对单季 fin_q (含 prev/prev2/prev4 LAG) 算 3 rule OR mask"""
    fin_q = fin_q.copy()
    fin_q['rev_growth']    = fin_q['or_yoy']         >= rev_growth_th
    fin_q['np_growth']     = fin_q['netprofit_yoy']  >= np_growth_th
    fin_q['gm_qoq_stable'] = (fin_q['grossprofit_margin'] > fin_q['gm_prev']) | \
                             ((fin_q['grossprofit_margin'] - fin_q['gm_prev']).abs() <= gm_tol)
    fin_q['gm_yoy_stable'] = (fin_q['grossprofit_margin'] > fin_q['gm_prev4']) | \
                             ((fin_q['grossprofit_margin'] - fin_q['gm_prev4']).abs() <= gm_tol)
    fin_q['np_jump']       = fin_q['netprofit_yoy'] - fin_q['np_prev']
    fin_q['reversal']      = (fin_q['np_jump'] >= np_jump_th) & fin_q['np_prev'].notna()
    fin_q['leader']        = (fin_q['or_yoy'] >= 80) & (fin_q['netprofit_yoy'] >= 80) & \
                             (fin_q['grossprofit_margin'] > fin_q['gm_prev'])

    rule_main_path = fin_q['rev_growth'] & fin_q['np_growth'] & fin_q['gm_qoq_stable'] & fin_q['gm_yoy_stable'] & (fin_q['reversal'] | fin_q['leader'])
    rule_reversal  = fin_q['rev_growth'] & fin_q['np_growth'] & fin_q['gm_qoq_stable'] & fin_q['gm_yoy_stable'] & fin_q['reversal']
    rule_np_surge  = (fin_q['netprofit_yoy'] > np_surge_floor) & fin_q['gm_qoq_stable'] & fin_q['gm_yoy_stable'] & (fin_q['or_yoy'] >= np_floor)
    return rule_main_path | rule_reversal | rule_np_surge


def main():
    import argparse
    p = argparse.ArgumentParser(description="blowout 历史回测")
    # 2026-10-14 改: 默认窗口动态算 (start=5 年前季度, end=最新已落盘季)
    from datetime import datetime
    from tools.storage.caches.quarter_utils import _quarter_of, latest_disclosed_quarter
    _end_q = latest_disclosed_quarter() or _quarter_of(datetime.now().strftime("%Y%m%d"))
    _5y_ago = _quarter_of((datetime.now().replace(year=datetime.now().year - 5)).strftime("%Y%m%d"))
    p.add_argument("--start", default=_5y_ago, help=f"起始季度 (默认 {_5y_ago}, 5 年前)")
    p.add_argument("--end",   default=_end_q,  help=f"结束季度 (默认 {_end_q}, 已落盘最新季)")
    p.add_argument("--hold-days", type=int, default=20, help="最长持有交易日 (默认20)")
    p.add_argument("--target", type=float, default=5.0, help="止盈%% (默认5%%)")
    p.add_argument("--stop", type=float, default=3.0, help="止损%% (默认3%%)")
    p.add_argument("--rev-yoy", type=float, default=15.0)
    p.add_argument("--np-yoy", type=float, default=20.0)
    p.add_argument("--gm-tol", type=float, default=5.0)
    p.add_argument("--np-jump", type=float, default=30.0)
    p.add_argument("--np-surge-floor", type=float, default=80.0)
    p.add_argument("--out", default="docs/blowout-backtest.md")
    args = p.parse_args()

    con = duckdb.connect()

    # 1) 加载所有 financials (2020Q1 之后够 5 年 + 1)
    files = sorted(list(Path("data/history/financials").glob("20*Q*.parquet")) +
                    list(Path("data/history/financials").glob("202*Q*.parquet")))
    # 过滤 range
    start_q = args.start
    end_q = args.end

    print(f"=== blowout 历史回测 ({start_q} - {end_q}, 持有 ≤{args.hold_days} 天, 止盈 {args.target}% / 止损 {args.stop}%) ===\n")
    print(f"阈值: rev≥{args.rev_yoy}% / np≥{args.np_yoy}% / jump≥{args.np_jump}pp / gm-tol={args.gm_tol}pp / np-surge>{args.np_surge_floor}%\n")

    # 一次加载所有 financials (in-memory LAG)
    all_fin = []
    for f in files:
        try:
            # 先查 schema, 然后 SELECT 字段 (避开 duckdb 列数 binder bug)
            cols = [r[0] for r in con.execute(f"SELECT * FROM read_parquet('{f}') LIMIT 0").description]
            needed = ['ts_code', 'end_date', 'or_yoy', 'netprofit_yoy', 'grossprofit_margin']
            present = [c for c in needed if c in cols]
            if 'or_yoy' not in present or 'netprofit_yoy' not in present:
                continue  # 跳过 schema 不全的文件 (e.g., 2025Q3)
            df = con.execute(f"SELECT {', '.join(present)} FROM read_parquet('{f}')").df()
            all_fin.append(df)
        except Exception as e:
            print(f"  [WARN] 跳过 {f.name}: {str(e)[:80]}")
    big = pd.concat(all_fin).sort_values(['ts_code', 'end_date']).reset_index(drop=True)
    print(f"加载 financials: {len(big)} 行 ({big['end_date'].nunique()} 季)\n")

    # LAG
    big['gm_prev']  = big.groupby('ts_code')['grossprofit_margin'].shift(1)
    big['gm_prev4'] = big.groupby('ts_code')['grossprofit_margin'].shift(4)
    big['np_prev']  = big.groupby('ts_code')['netprofit_yoy'].shift(1)

    # 2) K线不预先加载, 在 SQL 里直接 glob read_parquet 一次性 JOIN

    # 3) 对每个季报跑 rule + 算 hold_days 收益 (用 SQL 一次性 join)
    quarters = sorted(big['end_date'].unique())
    start_y, start_qn = int(start_q[:4]), int(start_q[5:])
    end_y, end_qn = int(end_q[:4]), int(end_q[5:])
    quarters = [q for q in quarters if (int(q[:4]), (int(q[4:6])-1)//3+1) >= (start_y, start_qn) and
                                       (int(q[:4]), (int(q[4:6])-1)//3+1) <= (end_y, end_qn)]

    results = []
    for q in quarters:
        fin_q = big[big['end_date'] == q].copy()
        if fin_q.empty:
            continue

        mask = compute_blowout_mask(fin_q, args.rev_yoy, args.np_yoy,
                                    args.gm_tol, args.np_jump, args.np_surge_floor)
        hits = fin_q[mask][['ts_code', 'netprofit_yoy']].copy()
        if hits.empty:
            continue    # 该季 0 命中 → 不进统计分母 (原实现塞 hold_return=0 会拉低均值)

        # 取信号日 + 之后 N 个交易日的完整 OHLC (按路径模拟止盈/止损)
        hit_codes = hits['ts_code'].tolist()
        codes_str = ','.join(repr(c) for c in hit_codes)
        q_int = int(q)
        ret_df = con.execute(f"""
            WITH ranked AS (
                SELECT
                    a.ts_code,
                    b.trade_date AS sig_date,
                    b.close AS sig_close,
                    ROW_NUMBER() OVER (PARTITION BY a.ts_code ORDER BY b.trade_date) AS rn_sig
                FROM (SELECT UNNEST([{codes_str}]) AS ts_code) a
                JOIN read_parquet('data/history/daily/*.parquet') b
                  ON b.ts_code = a.ts_code
                 AND CAST(b.trade_date AS INTEGER) >= {q_int}
            ),
            future AS (
                SELECT
                    a.ts_code,
                    a.sig_date,
                    a.sig_close,
                    b.trade_date AS bar_date,
                    b.open AS bar_open,
                    b.high AS bar_high,
                    b.low AS bar_low,
                    b.close AS bar_close,
                    ROW_NUMBER() OVER (PARTITION BY a.ts_code ORDER BY b.trade_date) AS rn_fut
                FROM ranked a
                JOIN read_parquet('data/history/daily/*.parquet') b
                  ON b.ts_code = a.ts_code
                 AND b.trade_date > a.sig_date
            )
            SELECT ts_code, sig_date, sig_close, bar_date, bar_open, bar_high, bar_low, bar_close
            FROM future
            WHERE rn_fut <= {args.hold_days}
        """).df()

        from tools.analysis.trade_simulator import simulate_trade

        for _, r in hits.iterrows():
            code = r['ts_code']
            np_yoy = r['netprofit_yoy']
            bars = ret_df[ret_df['ts_code'] == code].sort_values('bar_date')
            if bars.empty:
                continue
            # kline[0] = 信号日 (季报期后第一个交易日), 之后是持有窗口
            kline = [{
                "trade_date": str(bars.iloc[0]['sig_date']),
                "open": float(bars.iloc[0]['sig_close']),
                "high": float(bars.iloc[0]['sig_close']),
                "low": float(bars.iloc[0]['sig_close']),
                "close": float(bars.iloc[0]['sig_close']),
            }]
            for _, b in bars.iterrows():
                kline.append({
                    "trade_date": str(b['bar_date']),
                    "open": float(b['bar_open']),
                    "high": float(b['bar_high']),
                    "low": float(b['bar_low']),
                    "close": float(b['bar_close']),
                })
            trade = simulate_trade(kline, signal_index=0,
                                   holding_days=args.hold_days,
                                   take_profit_pct=args.target,
                                   stop_loss_pct=args.stop)
            if trade is None:
                continue    # 剩余K线不足持有期 (尾部季报), 不计入分母
            results.append({'quarter': q, 'code': code,
                            'entry_price': trade['entry_price'],
                            'exit_price': trade['exit_price'],
                            'hold_return': trade['return_pct'],
                            'exit_reason': trade['exit_reason'],
                            'exit_reason_label': trade['exit_reason_label'],
                            'holding_days': trade['holding_days'],
                            'max_gain_pct': trade['max_gain_pct'],
                            'max_drawdown_pct': trade['max_drawdown_pct'],
                            'np_yoy': np_yoy})

    # 4) 汇总
    df_res = pd.DataFrame(results)
    if df_res.empty:
        print("无命中,无法回测")
        return

    # 按季聚合
    by_q = df_res.groupby('quarter').agg(
        n_hits=('hold_return', 'count'),
        avg_return=('hold_return', 'mean'),
        median_return=('hold_return', 'median'),
        win_rate=('hold_return', lambda x: (x > 0).mean() * 100),
    ).reset_index()

    # 全局 (口径统一出口: tools/analysis/trade_simulator.summarize_trades)
    from tools.analysis.trade_simulator import summarize_trades
    summary = summarize_trades([{
        "return_pct": r["hold_return"],
        "exit_reason": r["exit_reason"],
        "holding_days": r["holding_days"],
        "max_gain_pct": r["max_gain_pct"],
        "max_drawdown_pct": r["max_drawdown_pct"],
    } for r in df_res.to_dict("records")])

    print(f"\n=== 全局汇总 ({summary['total']} 笔命中) ===")
    print(f"持有 ≤{args.hold_days} 天 | 止盈 {args.target}% | 止损 {args.stop}%:")
    print(f"  胜率 (实际盈亏>0):  {summary['win_rate']}%")
    print(f"  离场构成:          止盈 {summary['take_profit_count']} 笔 ({summary['take_profit_rate']}%) | "
          f"止损 {summary['stop_loss_count']} 笔 ({summary['stop_loss_rate']}%) | "
          f"到期平仓 {summary['expired_count']} 笔 ({summary['expired_rate']}%)")
    print(f"  平均收益:          {summary['avg_return']:+.2f}%")
    print(f"  中位收益:          {summary['median_return']:+.2f}%")
    print(f"  最大收益:          {summary['best_return']:+.2f}%")
    print(f"  最大亏损:          {summary['worst_return']:+.2f}%")
    print(f"  平均盈利/平均亏损: {summary['avg_win']:+.2f}% / {summary['avg_loss']:+.2f}%")
    print(f"  平均持有:          {summary['avg_holding_days']} 天")
    print(f"  平均最大浮盈:      {summary['avg_max_gain']:+.2f}%")
    print(f"  平均最大浮亏:      {summary['avg_max_drawdown']:+.2f}%\n")

    print(f"=== 按季汇总 (top 10 + bottom 5 by avg_return) ===")
    by_q_sorted = by_q.sort_values('avg_return', ascending=False)
    print(by_q_sorted.head(10).to_string(index=False))
    print("---")
    print(by_q_sorted.tail(5).to_string(index=False))

    # 5) 写 md 报告
    md_lines = [f"# Blowout 历史回测 ({start_q} - {end_q})\n\n"]
    md_lines.append(f"> **0 网络**, 走 DataStore (financials + K线 parquet)\n")
    md_lines.append(f"> 阈值: rev≥{args.rev_yoy}% / np≥{args.np_yoy}% / jump≥{args.np_jump}pp / gm-tol={args.gm_tol}pp / np-surge>{args.np_surge_floor}%\n")
    md_lines.append(f"> 交易口径: 信号日=季报期后首个交易日, 次日开盘入场, 持有 ≤**{args.hold_days} 个交易日**, "
                    f"盘中触及 **+{args.target}% 止盈** / **-{args.stop}% 止损**, 都没触及则到期收盘平仓\n\n")
    md_lines.append("## 全局汇总\n\n")
    md_lines.append(f"| 指标 | 值 |\n|---|---|\n")
    md_lines.append(f"| 总命中笔数 | {summary['total']} |\n")
    md_lines.append(f"| 胜率 (实际盈亏>0) | **{summary['win_rate']}%** |\n")
    md_lines.append(f"| 止盈率 | {summary['take_profit_rate']}% ({summary['take_profit_count']}) |\n")
    md_lines.append(f"| 止损率 | {summary['stop_loss_rate']}% ({summary['stop_loss_count']}) |\n")
    md_lines.append(f"| 到期平仓率 | {summary['expired_rate']}% ({summary['expired_count']}) |\n")
    md_lines.append(f"| 平均收益 | **{summary['avg_return']:+.2f}%** |\n")
    md_lines.append(f"| 中位收益 | {summary['median_return']:+.2f}% |\n")
    md_lines.append(f"| 最大收益 | {summary['best_return']:+.2f}% |\n")
    md_lines.append(f"| 最大亏损 | {summary['worst_return']:+.2f}% |\n")
    md_lines.append(f"| 平均持有 | {summary['avg_holding_days']} 天 |\n")
    md_lines.append(f"| 平均最大浮盈 | {summary['avg_max_gain']:+.2f}% |\n")
    md_lines.append(f"| 平均最大浮亏 | {summary['avg_max_drawdown']:+.2f}% |\n\n")

    md_lines.append("## 按季汇总 (按平均收益降序)\n\n")
    md_lines.append("| 季报 | 命中数 | 平均收益 % | 中位 % | 胜率 % |\n|---|---|---|---|---|\n")
    for _, r in by_q_sorted.iterrows():
        md_lines.append(f"| {r['quarter']} | {int(r['n_hits'])} | {r['avg_return']:+.2f} | {r['median_return']:+.2f} | {r['win_rate']:.1f} |\n")

    md_lines.append("\n## Top 20 命中 (按收益降序)\n\n")
    top20 = df_res.nlargest(20, 'hold_return')[['quarter', 'code', 'np_yoy', 'entry_price', 'exit_price', 'hold_return', 'exit_reason_label']]
    md_lines.append("| 季报 | 代码 | 净利 yoy % | 买入价 | 卖出价 | 收益 % | 离场原因 |\n|---|---|---|---|---|---|---|\n")
    for _, r in top20.iterrows():
        md_lines.append(f"| {r['quarter']} | {r['code']} | {r['np_yoy']:+.1f} | ¥{r['entry_price']:.2f} | ¥{r['exit_price']:.2f} | **{r['hold_return']:+.2f}** | {r['exit_reason_label']} |\n")

    md_lines.append("\n## Worst 10 命中\n\n")
    bot10 = df_res.nsmallest(10, 'hold_return')[['quarter', 'code', 'np_yoy', 'entry_price', 'exit_price', 'hold_return', 'exit_reason_label']]
    md_lines.append("| 季报 | 代码 | 净利 yoy % | 买入价 | 卖出价 | 收益 % | 离场原因 |\n|---|---|---|---|---|---|---|\n")
    for _, r in bot10.iterrows():
        md_lines.append(f"| {r['quarter']} | {r['code']} | {r['np_yoy']:+.1f} | ¥{r['entry_price']:.2f} | ¥{r['exit_price']:.2f} | **{r['hold_return']:+.2f}** | {r['exit_reason_label']} |\n")

    Path(args.out).parent.mkdir(parents=True, exist_ok=True)
    Path(args.out).write_text(''.join(md_lines), encoding='utf-8')
    print(f"\n📄 {args.out}")


if __name__ == "__main__":
    main()